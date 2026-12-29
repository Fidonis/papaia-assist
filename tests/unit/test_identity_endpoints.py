"""Calls of a service go to the provider's internal address (AR-08)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from standins.keycloak import ISSUER, StandInKeycloak

from app.api.approvals import Approvals
from app.auth.endpoints import back_channel
from app.connectors.connect import ServiceToken

BASE = "https://keycloak:8443/realms/papaia/protocol/openid-connect"


def test_the_endpoints_lie_beside_the_token_endpoint_of_the_core() -> None:
    assert back_channel(ISSUER, f"{BASE}/token") == BASE
    public = f"{ISSUER}/protocol/openid-connect"
    assert back_channel(ISSUER) == back_channel(ISSUER + "/") == public
    # An address of another form names no neighbours.
    assert back_channel(ISSUER, "https://proxy.example/oidc-token") == public


@pytest.mark.req("SE-03", "AR-08")
def test_an_approval_is_checked_and_answered_at_the_internal_address() -> None:
    kc = StandInKeycloak()
    urls: list[str] = []

    def wire(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return kc.handler(request)

    approvals = Approvals(
        httpx.AsyncClient(transport=httpx.MockTransport(wire)),
        issuer=ISSUER,
        gate_client="assist-gate",
        token_url=f"{BASE}/token",
        jwks_url=f"{BASE}/certs",
    )
    # Issuer and audience of the token stay the public issuer.
    channel = kc._jwt(sub="anna", aud=ISSUER, azp="assist-gate")
    kc.notified.append({"token": channel, "message": "Assist 1"})

    async def go() -> None:
        pending = await approvals.receive(f"Bearer {channel}", {"binding_message": "Assist 1"})
        await approvals.answer(pending.id, "anna", allow=True)

    asyncio.run(go())
    assert urls == [f"{BASE}/certs", f"{BASE}/ext/ciba/auth/callback"]
    assert [a for _, a in kc.answers] == [{"status": "SUCCEED"}]


@pytest.mark.req("AR-08")
def test_the_token_of_the_service_account_comes_from_the_internal_address() -> None:
    urls: list[str] = []

    def wire(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, content=json.dumps({"access_token": "t", "expires_in": 60}))

    def token(**over: Any) -> str:
        http = httpx.AsyncClient(transport=httpx.MockTransport(wire))
        service = ServiceToken(http, ISSUER, client_id="c", client_secret="s", **over)
        return asyncio.run(service())

    assert token(token_url=f"{BASE}/token") == token() == "t"
    assert urls == [f"{BASE}/token", f"{ISSUER}/protocol/openid-connect/token"]
