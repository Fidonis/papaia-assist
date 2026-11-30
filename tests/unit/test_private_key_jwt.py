"""Both clients of the assistant authenticate with `private_key_jwt` (ASS-39-A1).

The stand-in of the identity provider accepts a client only with a fresh assertion
signed by the key registered for it: no client secret, no HTTP Basic, no replay, no
foreign key. The gate (`assist-gate`) redeems codes, refreshes the standing grant and
exchanges it this way; the sign-in of the pages (`assist-api`) redeems its code this
way too.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from standins.keycloak import GATE, ISSUER, TOKEN_URL, StandInKeycloak, client_auth

from app.api.signin import WebSignIn
from app.auth.registry_grant import (
    REGISTRY,
    GateExchange,
    GrantMissingError,
    MemoryGrantStore,
    RegistryGrants,
)
from app.auth.sealed import SealedStore

ASSERTION = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Watching(StandInKeycloak):
    """The stand-in that keeps how every request to the provider authenticated."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[tuple[str, dict[str, list[str]], str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/certs"):
            form = parse_qs(request.content.decode())
            self.seen.append((request.url.path, form, request.headers.get("authorization", "")))
        return super().handler(request)


@pytest.mark.req("AR-08", "SE-02")
def test_the_gate_grants_and_exchanges_with_a_signed_assertion_only() -> None:
    kc = Watching()
    exchange = GateExchange(kc.client(), ISSUER, *GATE)
    grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
    run(grants.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    token = run(grants.token("anna"))
    assert token and kc.exchanges == 1
    grant_types = {f["grant_type"][0] for _, f, _ in kc.seen}
    assert grant_types == {
        "authorization_code",
        "refresh_token",
        "urn:ietf:params:oauth:grant-type:token-exchange",
    }
    for _, form, authorization in kc.seen:
        assert authorization == "", "no HTTP Basic"
        assert "client_secret" not in form
        assert form["client_assertion_type"] == [ASSERTION]
        assert form["client_id"] == ["assist-gate"]
    # Every request carries its own assertion (the provider takes each id once).
    assertions = [f["client_assertion"][0] for _, f, _ in kc.seen]
    assert len(set(assertions)) == len(assertions)


@pytest.mark.req("AR-08")
def test_ciba_and_the_end_of_a_session_authenticate_the_same_way() -> None:
    kc = Watching()
    exchange = GateExchange(kc.client(), ISSUER, *GATE)
    grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
    run(grants.ask("sub-anna", "anna"))
    kc.decide("anna", allow=True)
    assert run(grants.collect("sub-anna")) is True
    run(grants.revoke("sub-anna"))
    paths = [p for p, _, _ in kc.seen]
    assert any(p.endswith("/ext/ciba/auth") for p in paths)
    assert any(p.endswith("/revoke") for p in paths)
    for _, form, authorization in kc.seen:
        assert authorization == "" and "client_secret" not in form
        assert form["client_assertion_type"] == [ASSERTION]


@pytest.mark.req("AR-08")
def test_an_assertion_signed_with_another_key_is_refused() -> None:
    kc = StandInKeycloak()
    stranger = GateExchange(kc.client(), ISSUER, "assist-gate", client_auth())
    with pytest.raises(GrantMissingError) as refused:
        run(stranger.redeem(kc.code_for("anna"), "verifier", "http://a/cb"))
    assert refused.value.code == "ASSIST-GRANT-CODE"
    # The registered key still works, and the stand-in refused the stranger for its key.
    exchange = GateExchange(kc.client(), ISSUER, *GATE)
    grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
    run(grants.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    assert run(grants.token("anna", REGISTRY))


@pytest.mark.req("AR-08")
def test_the_stand_in_refuses_a_client_secret_and_a_replayed_assertion() -> None:
    kc = StandInKeycloak()
    with httpx.Client(transport=httpx.MockTransport(kc.handler)) as http:
        secret = http.post(
            TOKEN_URL,
            data={"grant_type": "refresh_token", "refresh_token": "x"},
            auth=("assist-gate", "gate-secret"),
        )
        assert secret.status_code == 401  # noqa: PLR2004
        posted = http.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": "x",
                "client_id": "assist-gate",
                "client_secret": "gate-secret",
            },
        )
        assert posted.status_code == 401  # noqa: PLR2004
        form: dict[str, str] = {"grant_type": "refresh_token", "refresh_token": "x"}
        GATE[1].apply("assist-gate", TOKEN_URL, time.time(), form, {})
        assert http.post(TOKEN_URL, data=form).status_code == 400  # noqa: PLR2004 - client ok
        assert http.post(TOKEN_URL, data=form).status_code == 401  # noqa: PLR2004 - replay


@pytest.mark.req("SE-56", "AR-18")
def test_the_sign_in_of_the_pages_redeems_its_code_with_an_assertion() -> None:
    seen: list[dict[str, list[str]]] = []
    auth = client_auth()

    def token_endpoint(request: httpx.Request) -> httpx.Response:
        seen.append(parse_qs(request.content.decode()))
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 300})

    signin = WebSignIn(
        issuer=ISSUER,
        client_id="assist-api",
        client_auth=auth,
        public_url="https://assistant.example.test",
        http=httpx.AsyncClient(transport=httpx.MockTransport(token_endpoint)),
        token_url="http://keycloak:8080/realms/papaia/protocol/openid-connect/token",
    )
    _, cookie = signin.start("/settings")
    state = signin._open(cookie)["state"]  # noqa: SLF001 - the flow cookie of this process
    tokens, _ = run(signin.finish(cookie, state, "the-code"))
    assert tokens.access == "tok"  # noqa: S105 - stand-in value
    (form,) = seen
    assert "client_secret" not in form
    assert form["client_id"] == ["assist-api"]
    assert form["client_assertion_type"] == [ASSERTION]
    assert form["grant_type"] == ["authorization_code"]
