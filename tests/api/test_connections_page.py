"""Page "Connections": the person adds an account once for every service (ADR 0020).

The page calls the platform's connection registry with the person's own
session; checked against a stand-in of the registry.
"""

from __future__ import annotations

from typing import Any

import pytest
from standins.connect import StandInPersonRegistry

from app.api.app import create_app
from app.api.auth import StaticVerifier
from app.api.state import Installation

from .asgi import Client
from .platform import platform
from .test_pages import TOKENS, signed_in


def client(**kw: object) -> tuple[Client, StandInPersonRegistry]:
    reg = StandInPersonRegistry()
    s = Installation(connections=reg, platform=platform(), **kw)  # type: ignore[arg-type]
    return Client(create_app(s, StaticVerifier(TOKENS))), reg


@pytest.mark.req("FA-11", "SE-04", "AR-18")
def test_the_person_adds_a_mailbox_once_and_sees_it_without_the_password() -> None:
    c, reg = client()
    page = c.get("/connections", headers=signed_in())
    assert page.status_code == 200 and "mail.example.test" in page.text
    r = c.post(
        "/connections",
        headers=signed_in(),
        data={
            "csrf": "c1",
            "target": "t-imap",
            "label": "Mein Postfach",
            "username": "anna@example.test",
            "password": "pw-geheim",
        },
    )
    assert r.status_code == 303 and r.headers["location"] == "/connections"
    [acc] = reg.accounts.values()
    assert reg.secrets[acc["id"]] == {"password": "pw-geheim"}
    page = c.get("/connections", headers=signed_in())
    assert "Mein Postfach" in page.text and "pw-geheim" not in page.text
    assert 'type="password"' in page.text and 'autocomplete="new-password"' in page.text


@pytest.mark.req("SE-56")
def test_adding_needs_the_form_token() -> None:
    c, reg = client()
    r = c.post(
        "/connections",
        headers=signed_in(),
        data={"csrf": "wrong", "target": "t-imap", "label": "x", "username": "a", "password": "p"},
    )
    assert r.status_code == 403 and reg.accounts == {}


@pytest.mark.req("FA-11")
def test_a_calendar_account_carries_its_path() -> None:
    c, reg = client()
    c.post(
        "/connections",
        headers=signed_in(),
        data={
            "csrf": "c1",
            "target": "t-cal",
            "label": "Kalender",
            "username": "anna",
            "password": "p",
            "path": "/cal/anna/",
        },
    )
    [acc] = reg.accounts.values()
    assert acc["path"] == "/cal/anna/"


@pytest.mark.req("SE-04")
def test_the_person_chooses_the_services_and_deletes_the_account() -> None:
    c, reg = client()
    c.post(
        "/connections",
        headers=signed_in(),
        data={"csrf": "c1", "target": "t-imap", "label": "P", "username": "a", "password": "p"},
    )
    [aid] = reg.accounts
    r = c.post(
        f"/connections/{aid}/services",
        headers=signed_in(),
        data={"csrf": "c1", "service": "assist"},
    )
    assert r.status_code == 303 and reg.accounts[aid]["services"] == ["assist"]
    r = c.post(f"/connections/{aid}/delete", headers=signed_in(), data={"csrf": "c1"})
    assert r.status_code == 303 and reg.accounts == {}


@pytest.mark.req("FA-11")
def test_a_refusal_of_the_registry_is_shown_as_text() -> None:
    c, _ = client()
    r = c.post(
        "/connections",
        headers=signed_in(**{"Accept-Language": "de"}),
        data={"csrf": "c1", "target": "t-unknown", "label": "x", "username": "a", "password": "p"},
    )
    assert r.status_code == 409
    assert "freigegeben" in r.text


@pytest.mark.req("AR-18")
def test_without_the_registry_the_page_is_not_there() -> None:
    """ASS-40-A6: no page offers what the installation cannot do."""
    c = Client(create_app(Installation(), StaticVerifier(TOKENS)))
    r = c.get("/connections", headers=signed_in(**{"Accept-Language": "de"}))
    assert r.status_code == 404
    assert 'href="/connections"' not in c.get("/chat", headers=signed_in()).text


@pytest.mark.req("AR-18")
@pytest.mark.parametrize("path", ["/chat", "/connections", "/settings", "/transparency"])
def test_every_page_has_the_navigation_and_the_other_modules_of_the_catalog(path: str) -> None:
    """ASS-44-A1: the other modules come from the platform catalog only."""
    c, _ = client()
    r = c.get(path, headers=signed_in())
    assert r.status_code == 200
    for href in ("/chat", "/connections", "/settings", "/transparency"):
        assert f'href="{href}"' in r.text
    # Visible for every person in the kit's catalog; Studio needs a role anna lacks.
    assert 'href="https://chat.example.org/"' in r.text
    assert "https://studio.example.org/" not in r.text
    assert 'aria-current="page"' in r.text


class StandInGate:
    """assist-gate as the page sees it (ADR 0027)."""

    def __init__(self) -> None:
        self.grants: dict[str, tuple[str, str, str]] = {}
        self.collected: list[str] = []

    async def granted(self, person: str) -> bool:
        return person in self.grants

    async def grant(self, person: str, code: str, verifier: str, redirect_uri: str) -> None:
        self.grants[person] = (code, verifier, redirect_uri)

    async def revoke(self, person: str) -> None:
        self.grants.pop(person, None)

    async def collect(self, person: str) -> bool:
        self.collected.append(person)
        return True


def grant_client() -> tuple[Client, StandInGate]:
    from app.api.registry_grant_flow import GrantFlow  # noqa: PLC0415

    gate = StandInGate()
    flow = GrantFlow(
        gate,
        issuer="http://kc.test/realms/papaia",
        client_id="assist-gate",
        public_url="http://assist.test",
    )
    s = Installation(connections=StandInPersonRegistry(), registry_grant=flow)
    return Client(create_app(s, StaticVerifier(TOKENS))), gate


@pytest.mark.req("SE-03", "SE-02")
def test_the_person_grants_assist_to_work_with_their_own_sign_in() -> None:
    from urllib.parse import parse_qs, urlparse  # noqa: PLC0415

    c, gate = grant_client()
    page = c.get("/connections", headers=signed_in())
    assert 'action="/connections/grant"' in page.text
    r = c.post("/connections/grant", headers=signed_in(), data={"csrf": "c1"})
    assert r.status_code == 303
    url = urlparse(r.headers["location"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.path == "/realms/papaia/protocol/openid-connect/auth"
    assert q["client_id"] == "assist-gate" and q["code_challenge_method"] == "S256"
    assert set(q["scope"].split()) == {"openid", "offline_access", "aud-assist-gate"}
    assert q["redirect_uri"] == "http://assist.test/connections/grant/callback"
    flow = r.headers["set-cookie"].split("assist_grant=", 1)[1].split(";", 1)[0]
    back = c.get(
        f"/connections/grant/callback?state={q['state']}&code=code-1",
        headers=signed_in(Cookie=f"assist_csrf=c1; assist_grant={flow}"),
    )
    assert back.status_code == 303 and back.headers["location"] == "/connections"
    code, verifier, redirect = gate.grants["anna"]
    assert code == "code-1" and verifier and redirect == q["redirect_uri"]
    page = c.get("/connections", headers=signed_in())
    assert 'action="/connections/grant/revoke"' in page.text
    r = c.post("/connections/grant/revoke", headers=signed_in(), data={"csrf": "c1"})
    assert r.status_code == 303 and gate.grants == {}


@pytest.mark.req("SE-03", "SE-56")
def test_a_grant_needs_the_form_token_and_the_matching_state() -> None:
    c, gate = grant_client()
    assert c.post("/connections/grant", headers=signed_in(), data={"csrf": "x"}).status_code == 403
    r = c.post("/connections/grant", headers=signed_in(), data={"csrf": "c1"})
    flow = r.headers["set-cookie"].split("assist_grant=", 1)[1].split(";", 1)[0]
    bad = c.get(
        "/connections/grant/callback?state=other&code=code-1",
        headers=signed_in(Cookie=f"assist_csrf=c1; assist_grant={flow}"),
    )
    assert bad.status_code == 400 and gate.grants == {}
    nocookie = c.get("/connections/grant/callback?state=s&code=c", headers=signed_in())
    assert nocookie.status_code == 400
    r = c.post("/connections/grant/revoke", headers=signed_in(), data={"csrf": "x"})
    assert r.status_code == 403


def approval_client() -> tuple[Client, Any, Any, StandInGate]:
    from standins.keycloak import ISSUER, StandInKeycloak  # noqa: PLC0415

    from app.api.approvals import Approvals  # noqa: PLC0415
    from app.api.registry_grant_flow import GrantFlow  # noqa: PLC0415

    kc = StandInKeycloak()
    approvals = Approvals(kc.client(), issuer=ISSUER, gate_client="assist-gate")
    gate = StandInGate()
    flow = GrantFlow(gate, issuer=ISSUER, client_id="assist-gate", public_url="http://assist.test")
    s = Installation(connections=StandInPersonRegistry(), approvals=approvals, registry_grant=flow)
    return Client(create_app(s, StaticVerifier(TOKENS))), kc, approvals, gate


@pytest.mark.req("SE-03", "SE-02")
def test_the_person_confirms_a_request_of_assist_with_a_tap() -> None:
    import jwt as pyjwt  # noqa: PLC0415

    c, kc, approvals, gate = approval_client()
    channel = kc._jwt(sub="anna", aud="http://kc.test/realms/papaia", azp="assist-gate")
    kc.notified.append({"token": channel, "message": "Assist 4821"})
    body = {"login_hint": "anna", "binding_message": "Assist 4821", "scope": "openid"}
    r = c.post("/ciba/notify", headers={"Authorization": f"Bearer {channel}"}, json=body)
    assert r.status_code == 201
    page = c.get("/connections", headers=signed_in())
    assert "Assist 4821" in page.text and "/connections/approval/" in page.text
    [pending] = approvals.pending_of("anna")
    r = c.post(
        f"/connections/approval/{pending.id}",
        headers=signed_in(),
        data={"csrf": "c1", "allow": "1"},
    )
    assert r.status_code == 303
    [(token, answer)] = kc.answers
    assert pyjwt.decode(token, options={"verify_signature": False})["sub"] == "anna"
    assert answer == {"status": "SUCCEED"} and approvals.pending_of("anna") == []
    assert gate.collected == ["anna"]  # the gate fetches the approved session once


@pytest.mark.req("SE-03")
def test_a_notification_not_from_the_identity_provider_is_refused() -> None:
    import jwt as pyjwt  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: PLC0415

    c, kc, approvals, gate = approval_client()
    body = {"login_hint": "anna", "binding_message": "Assist 1"}
    forged_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = pyjwt.encode(
        {
            "sub": "anna",
            "iss": "http://kc.test/realms/papaia",
            "aud": "http://kc.test/realms/papaia",
            "azp": "assist-gate",
            "exp": 9_999_999_999,
            "iat": 1,
        },
        forged_key,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    for auth in (
        "",
        f"Bearer {forged}",
        "Bearer " + kc._jwt(sub="anna", aud="http://kc.test/realms/papaia", azp="other"),
    ):
        r = c.post("/ciba/notify", headers={"Authorization": auth} if auth else {}, json=body)
        assert r.status_code == 401
    assert approvals.pending_of("anna") == []


@pytest.mark.req("SE-03")
def test_another_person_cannot_answer_the_request() -> None:
    c, kc, approvals, gate = approval_client()
    channel = kc._jwt(sub="ben", aud="http://kc.test/realms/papaia", azp="assist-gate")
    c.post(
        "/ciba/notify",
        headers={"Authorization": f"Bearer {channel}"},
        json={"login_hint": "ben", "binding_message": "Assist 2"},
    )
    [pending] = approvals.pending_of("ben")
    page = c.get("/connections", headers=signed_in())
    assert "Assist 2" not in page.text
    r = c.post(
        f"/connections/approval/{pending.id}",
        headers=signed_in(),
        data={"csrf": "c1", "allow": "1"},
    )
    assert r.status_code == 404 and kc.answers == []


@pytest.mark.req("SE-03")
def test_a_request_shows_even_while_the_registry_is_not_set_up() -> None:
    from standins.keycloak import ISSUER, StandInKeycloak  # noqa: PLC0415

    from app.api.approvals import Approvals  # noqa: PLC0415

    kc = StandInKeycloak()
    approvals = Approvals(kc.client(), issuer=ISSUER, gate_client="assist-gate")
    c = Client(create_app(Installation(approvals=approvals), StaticVerifier(TOKENS)))
    channel = kc._jwt(sub="anna", aud=ISSUER, azp="assist-gate")
    c.post(
        "/ciba/notify",
        headers={"Authorization": f"Bearer {channel}"},
        json={"login_hint": "anna", "binding_message": "Assist-7"},
    )
    page = c.get("/connections", headers=signed_in())
    assert page.status_code == 200 and "Assist-7" in page.text
    # Without the registry the page holds the request alone: no accounts, no grant.
    assert 'id="as-accounts"' not in page.text and 'action="/connections/grant"' not in page.text
