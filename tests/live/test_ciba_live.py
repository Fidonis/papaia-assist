"""A tap of the person opens a grant window (SE-02, SE-03; ADR 0027, CIBA).

Live: the development Keycloak with CIBA for assist-gate, started with
`ASSIST_DEV_CIBA_CHANNEL_URI=http://host.docker.internal:56541/ciba/notify`.
The test serves assist-api's pages on 127.0.0.1:56541; Keycloak notifies it,
the person confirms on the page "Connections", the gate fetches the
person's offline session once and exchanges it for a registry token. The page's
sign-in is a static stand-in; Keycloak, its notification, its signed channel
token and the callback are real.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time

import httpx
import jwt
import pytest
import uvicorn
from dev_identity import dev_auth

from app.api.app import create_app
from app.api.approvals import Approvals
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.registry_grant import GateExchange, MemoryGrantStore, RegistryGrants
from app.auth.sealed import SealedStore

from .test_connect_live import ISSUER, _person

pytestmark = [pytest.mark.live, pytest.mark.stack]

PORT = 56541


@pytest.mark.req("SE-02", "SE-03")
def test_a_tap_on_the_page_opens_a_window_for_the_persons_token() -> None:
    anna = str(jwt.decode(_person("anna"), options={"verify_signature": False})["sub"])
    approvals = Approvals(httpx.AsyncClient(timeout=10), issuer=ISSUER, gate_client="assist-gate")
    app = create_app(
        Installation(approvals=approvals),
        StaticVerifier({"t-anna": Caller(anna, frozenset({"assist-member"}))}),
    )
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="warning"))  # noqa: S104 - Keycloak in its container calls in
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    cookies = {"assist_csrf": "c1"}
    bearer = {"Authorization": "Bearer t-anna"}

    async def go() -> None:
        grants = RegistryGrants(
            MemoryGrantStore(),
            SealedStore.with_new_master_key(),
            GateExchange(
                httpx.AsyncClient(timeout=10),
                ISSUER,
                "assist-gate",
                dev_auth("assist-gate"),
            ),
            window_s=3600,
        )
        code = await grants.ask(anna, "anna")
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{PORT}", cookies=cookies, headers=bearer
        ) as web:
            for _ in range(50):
                page = await web.get("/connections")
                if f"Assist-{code}" in page.text:
                    break
                await asyncio.sleep(0.2)
            assert f"Assist-{code}" in page.text, "no notification from Keycloak"
            [rid] = re.findall(r"/connections/approval/([\w-]+)", page.text)
            r = await web.post(f"/connections/approval/{rid}", data={"csrf": "c1", "allow": "1"})
            assert r.status_code == 303  # noqa: PLR2004
        assert await grants.collect(anna)  # what assist-api asks the gate after the tap
        assert await grants.granted(anna)
        claims = jwt.decode(await grants.token(anna), options={"verify_signature": False})
        assert (claims["aud"], claims["sub"], claims["azp"]) == (
            "papaia-connect",
            anna,
            "assist-gate",
        )
        await grants.revoke(anna)

    try:
        asyncio.run(go())
    finally:
        server.should_exit = True
        thread.join(5)
