"""Person and roles from the identity provider (ASS-03, PLT-29, PLT-11; SE-56).

assist-api checks every request with the kit's check chain against the realm
keys: one audience `assist-api`, `azp` in the allow list (the own sign-in
client always), `sub` as the person's key, roles only from the flat `roles`
claim, the revocation list of papaia-lifecycle and the sessions ended by the
identity provider's back-channel logout. The realm is a stand-in here.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from papaia_kit.authz import RevocationLoader
from standins.keycloak import client_auth
from standins.realm import API, ISSUER, StandInLifecycle, StandInRealm

from app.api.app import create_app
from app.api.auth import AuthError
from app.api.sessions import TokenSet
from app.api.signin import WebSignIn
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.auth.realm import (
    BackChannelLogout,
    EndedSessions,
    LogoutTokens,
    RealmVerifier,
    allowlist_with_own_client,
    realm_chain,
)
from app.services.main import realm_from_env

from .asgi import Client

LOGOUT = "/signin/backchannel-logout"
SETTINGS = "/api/v1/me/settings"
RELOAD_S = 15.0


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


class Stack:
    """assist-api with the realm stand-in, the lifecycle stand-in and the audit rows."""

    def __init__(self, tmp: Path, allow: dict[str, list[str]] | None = None) -> None:
        self.realm, self.life, self.clock = StandInRealm(), StandInLifecycle(), Clock()
        self.rows: list[dict[str, Any]] = []
        self.folder = tmp
        (tmp / "revocations.pub.pem").write_bytes(self.life.public_pem())
        self.publish([])
        self.loader = RevocationLoader(tmp, clock=self.clock)
        audit = AuditLog(emit=self.rows.append)
        document = {"version": 1, "audiences": {API: allow}} if allow else None
        chain = realm_chain(
            ISSUER,
            self.realm.keys(),
            allowlist=allowlist_with_own_client(document, own_client=API),
            revocations=self.loader.current,
            audit=audit,
        )
        self.ended = EndedSessions()
        self.verifier = RealmVerifier(chain, ended=self.ended)
        signin = WebSignIn(
            issuer=ISSUER,
            client_id=API,
            client_auth=client_auth(),
            public_url="https://assistant.example.test",
            http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
            backchannel=BackChannelLogout(
                LogoutTokens(self.realm.keys(), issuer=ISSUER, client_id=API),
                self.ended,
                audit,
            ),
        )
        self.signin = signin
        self.audit = audit
        self.app: FastAPI = create_app(Installation(audit=audit), self.verifier, signin=signin)
        self.client = Client(self.app)

    def publish(self, entries: list[tuple[str, int]]) -> None:
        data, signature = self.life.document(entries)
        (self.folder / "revocations.json").write_bytes(data)
        (self.folder / "revocations.json.sig").write_bytes(signature)

    def get(self, path: str, token: str, **headers: str) -> httpx.Response:
        return self.client.get(path, headers={"Authorization": f"Bearer {token}", **headers})

    def page(self, path: str, token: str) -> httpx.Response:
        """A page with a session on the server for `token`, as the sign-in leaves it."""
        session_id, _ = asyncio.run(
            self.signin.sessions.start(
                TokenSet(access=token, expires_in=300), audit=self.audit, correlation_id="c-page"
            )
        )
        return self.client.get(path, headers={"Cookie": f"assist_session={session_id}"})

    def logout(self, token: str, **extra: str) -> httpx.Response:
        return self.client.post(LOGOUT, data={"logout_token": token, **extra})


def _no_token_in(rows: list[dict[str, Any]], *tokens: str) -> None:
    text = json.dumps(rows)
    for token in tokens:
        for part in token.split("."):
            assert part not in text


@pytest.mark.req("SE-56")
def test_the_person_is_the_tokens_sub_and_the_role_comes_from_the_realm(tmp_path: Path) -> None:
    s = Stack(tmp_path)
    token = s.realm.token("sub-anna")
    caller = s.verifier.verify(token)
    assert caller.subject == "sub-anna"
    assert caller.roles == {"assist-member"}
    assert caller.name == "Sub-anna"
    assert s.get(SETTINGS, token).status_code == 200  # noqa: PLR2004


@pytest.mark.req("SE-56")
def test_a_role_outside_the_flat_roles_claim_does_not_count(tmp_path: Path) -> None:
    s = Stack(tmp_path)
    token = s.realm.token(
        "sub-anna", roles=("user",), resource_access={API: {"roles": ["assist-member"]}}
    )
    r = s.get(SETTINGS, token)
    assert r.status_code == 403 and r.json()["code"] == "ASSIST-API-FORBIDDEN"  # noqa: PLR2004


@pytest.mark.req("SE-56")
def test_a_member_is_not_an_administrator(tmp_path: Path) -> None:
    s = Stack(tmp_path)
    assert s.get("/api/v1/assistants", s.realm.token("sub-anna")).status_code == 403  # noqa: PLR2004
    admin = s.realm.token("sub-erik", roles=("assist-member", "assist-admin"))
    assert s.get("/api/v1/assistants", admin).status_code == 200  # noqa: PLR2004


@pytest.mark.req("SE-56")
def test_a_token_with_a_second_audience_or_a_foreign_party_is_refused(tmp_path: Path) -> None:
    s = Stack(tmp_path)
    two = s.realm.token("sub-anna", aud=[API, "papaia-connect"])
    foreign = s.realm.token("sub-anna", azp="papaia-studio-gateway")
    other = s.realm.token("sub-anna", aud="mcp-paperless")
    for token in (two, foreign, other):
        assert s.get(SETTINGS, token).status_code == 401  # noqa: PLR2004


@pytest.mark.req("SE-56")
def test_another_module_gets_only_the_effects_the_allow_list_releases(tmp_path: Path) -> None:
    s = Stack(tmp_path, allow={"papaia-me": ["read"]})
    token = s.realm.token("sub-anna", azp="papaia-me")
    assert s.get(SETTINGS, token).status_code == 200  # noqa: PLR2004
    r = s.client.patch(
        SETTINGS, headers={"Authorization": f"Bearer {token}"}, json={"assistant_name": "Mia"}
    )
    assert r.status_code == 403  # noqa: PLR2004


@pytest.mark.req("SE-56")
def test_a_revoked_person_is_refused_within_one_reload_of_the_list(tmp_path: Path) -> None:
    s = Stack(tmp_path)
    issued = int(time.time()) - 5
    ben = s.realm.token("sub-ben", iat=issued)
    anna = s.realm.token("sub-anna", iat=issued)
    assert s.get(SETTINGS, ben).status_code == 200  # noqa: PLR2004
    # papaia-lifecycle lists ben; the module reads the list again after at most 15 s.
    s.publish([("sub-ben", issued + 1)])
    s.clock.now += RELOAD_S
    r = s.get(SETTINGS, ben)
    assert r.status_code == 401 and r.json()["code"] == "ASSIST-API-UNAUTHENTICATED"  # noqa: PLR2004
    assert s.page("/settings", ben).status_code == 303  # noqa: PLR2004
    assert s.get(SETTINGS, anna).status_code == 200  # noqa: PLR2004
    assert RELOAD_S < 300  # noqa: PLR2004
    denied = [row for row in s.rows if row["result"] == "denied"]
    assert denied and denied[-1]["sub"] == "sub-ben"
    assert denied[-1]["error_code"] == "PK-IDENTITY-001"
    _no_token_in(s.rows, ben, anna)


@pytest.mark.req("SE-56")
def test_a_list_that_never_verified_answers_503_and_starts_no_sign_in(tmp_path: Path) -> None:
    """A list is there and cannot be checked: refused, but not as signed out."""
    s = Stack(tmp_path)
    token = s.realm.token("sub-anna")
    good = (tmp_path / "revocations.json.sig").read_bytes()
    (tmp_path / "revocations.json.sig").write_bytes(b"0" * 64)
    r = s.get(SETTINGS, token)
    assert r.status_code == 503 and r.json()["code"] == "ASSIST-API-UNAVAILABLE"  # noqa: PLR2004
    page = s.page("/settings", token)
    assert page.status_code == 503 and "location" not in page.headers  # noqa: PLR2004
    # The list verifies: the same token counts again, without a restart.
    (tmp_path / "revocations.json.sig").write_bytes(good)
    s.clock.now += RELOAD_S
    assert s.get(SETTINGS, token).status_code == 200  # noqa: PLR2004


@pytest.mark.req("SE-56")
def test_a_stale_list_keeps_the_revoked_person_out(tmp_path: Path) -> None:
    s = Stack(tmp_path)
    issued = int(time.time()) - 5
    ben, anna = (s.realm.token(sub, iat=issued) for sub in ("sub-ben", "sub-anna"))
    s.publish([("sub-ben", issued + 1)])
    assert s.get(SETTINGS, ben).status_code == 401  # noqa: PLR2004
    (tmp_path / "revocations.json").unlink()
    s.clock.now += 3600
    assert s.get(SETTINGS, ben).status_code == 401  # noqa: PLR2004
    assert s.get(SETTINGS, anna).status_code == 200  # noqa: PLR2004


@pytest.mark.req("SE-56")
def test_assist_api_reads_the_list_with_the_one_variable_the_core_sets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The start of assist-api with the environment of a real installation, no own variable."""
    s = Stack(tmp_path)
    issued = int(time.time()) - 5
    s.publish([("sub-ben", issued + 1)])
    monkeypatch.setattr("app.services.main.JwksCache", lambda _fetch: s.realm.keys())
    env = {"ASSIST_OIDC_ISSUER": ISSUER, "PAPAIA_REVOCATIONS_DIR": str(tmp_path)}
    verifier, _, _ = realm_from_env(env)
    assert verifier.verify(s.realm.token("sub-anna", iat=issued)).subject == "sub-anna"
    with pytest.raises(AuthError) as no:
        verifier.verify(s.realm.token("sub-ben", iat=issued))
    assert no.value.status == 401  # noqa: PLR2004


@pytest.mark.req("SE-56")
def test_back_channel_logout_ends_the_session_of_that_sid_only(tmp_path: Path) -> None:
    s = Stack(tmp_path)
    ended = s.realm.token("sub-anna", sid="sid-1")
    other = s.realm.token("sub-anna", sid="sid-2")
    assert s.page("/settings", ended).status_code == 200  # noqa: PLR2004
    logout = s.realm.logout_token(sub="sub-anna", sid="sid-1")
    r = s.logout(logout)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"  # noqa: PLR2004
    # The page session of that provider session is gone from the store as well.
    assert not s.signin.session_rows.rows  # type: ignore[attr-defined]
    assert s.page("/settings", ended).status_code == 303  # noqa: PLR2004
    assert s.get(SETTINGS, ended).status_code == 401  # noqa: PLR2004
    assert s.get(SETTINGS, other).status_code == 200  # noqa: PLR2004
    ends = [row for row in s.rows if row.get("operation") == "session_end"]
    assert len(ends) == 1
    end = ends[0]
    assert end["format"] == "papaia.audit/1" and end["event"] == "operation"
    assert (end["sub"], end["effect"], end["result"]) == ("sub-anna", "delete", "allowed")
    assert end["correlation_id"] and end["writer"] == "papaia-assist/assist-api"
    _no_token_in(s.rows, ended, other, logout)


@pytest.mark.req("SE-56")
def test_back_channel_logout_without_sid_ends_every_earlier_session_of_the_person(
    tmp_path: Path,
) -> None:
    s = Stack(tmp_path)
    before = s.realm.token("sub-anna", sid="sid-1", iat=int(time.time()) - 5)
    ben = s.realm.token("sub-ben")
    assert s.logout(s.realm.logout_token(sub="sub-anna", sid=None)).status_code == 200  # noqa: PLR2004
    assert s.get(SETTINGS, before).status_code == 401  # noqa: PLR2004
    assert s.get(SETTINGS, ben).status_code == 200  # noqa: PLR2004


@pytest.mark.req("SE-56")
@pytest.mark.parametrize(
    "change",
    [
        {"aud": "assist-gate"},
        {"iss": "https://elsewhere.example.test/realms/papaia"},
        {"events": None},
        {"events": {"http://schemas.openid.net/event/other": {}}},
        {"nonce": "n-1"},
        {"jti": None},
        {"iat": None},
        {"sub": None, "sid": None},
    ],
)
def test_a_logout_token_that_breaks_the_rules_is_refused(
    tmp_path: Path, change: dict[str, Any]
) -> None:
    s = Stack(tmp_path)
    session = s.realm.token("sub-anna", sid="sid-1")
    fields = {"sub": "sub-anna", "sid": "sid-1", **change}
    sub, sid = fields.pop("sub"), fields.pop("sid")
    aud = fields.pop("aud", API)
    r = s.logout(s.realm.logout_token(sub=sub, sid=sid, aud=aud, **fields))
    assert r.status_code == 400  # noqa: PLR2004
    assert s.get(SETTINGS, session).status_code == 200  # noqa: PLR2004
    assert not [row for row in s.rows if row.get("operation") == "session_end"]


@pytest.mark.req("SE-56")
def test_an_access_token_or_a_foreign_signature_is_no_logout_token(tmp_path: Path) -> None:
    s = Stack(tmp_path)
    session = s.realm.token("sub-anna", sid="sid-1")
    forged = StandInRealm().logout_token(sub="sub-anna", sid="sid-1")
    for bad in (session, forged, "not-a-token", ""):
        assert s.logout(bad).status_code == 400  # noqa: PLR2004
    good = s.realm.logout_token(sub="sub-anna", sid="sid-1")
    assert s.logout(good, extra="1").status_code == 400  # noqa: PLR2004
    r = s.client.post(LOGOUT, json={"logout_token": good})
    assert r.status_code == 400  # noqa: PLR2004
    assert s.get(SETTINGS, session).status_code == 200  # noqa: PLR2004
