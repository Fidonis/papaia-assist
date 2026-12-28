"""Page sign-in through the development Keycloak, end to end (AR-18, SE-56)."""

from __future__ import annotations

import asyncio
import html
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from dev_identity import dev_auth

from app.api.app import create_app
from app.api.signin import WebSignIn
from app.api.state import Installation
from app.services.main import realm_from_env

from .test_oidc_live import ISSUER, VALUES

pytestmark = [pytest.mark.live, pytest.mark.stack]


def _verifier() -> Any:
    # The module's check chain against the development realm (sign-in client assist-web).
    env = {"ASSIST_OIDC_ISSUER": ISSUER, "ASSIST_WEB_CLIENT_ID": "assist-web"}
    return realm_from_env(env)[0]


PUBLIC = "http://localhost:56500"


@pytest.mark.req("AR-18", "SE-56")
def test_person_signs_in_and_sees_the_settings_page() -> None:
    async def flow() -> None:
        signin = WebSignIn(
            issuer=ISSUER,
            client_id="assist-web",
            client_auth=dev_auth("assist-web"),
            public_url=PUBLIC,
            http=httpx.AsyncClient(),
        )
        app = create_app(Installation(), _verifier(), signin=signin)
        transport = httpx.ASGITransport(app=app)
        async with (
            httpx.AsyncClient(transport=transport, base_url=PUBLIC) as module,
            httpx.AsyncClient() as browser,
        ):
            r = await module.get("/settings")
            r = await module.get(r.headers["location"])
            login = await browser.get(r.headers["location"])
            assert login.status_code == 200  # noqa: PLR2004
            action = html.unescape(re.search(r'action="([^"]+)"', login.text).group(1))  # type: ignore[union-attr]
            # Keycloak marks its cookies Secure; a browser sends them to
            # localhost over http (secure context), httpx does not, so pass them on.
            jar = "; ".join(h.split(";", 1)[0] for h in login.headers.get_list("set-cookie"))
            r = await browser.post(
                action,
                data={"username": "anna", "password": VALUES["ASSIST_DEV_USER_PASSWORD"]},
                headers={"Cookie": jar},
            )
            back = urlsplit(r.headers["location"])
            assert f"{back.scheme}://{back.netloc}{back.path}" == f"{PUBLIC}/signin/callback"
            q = {k: v[0] for k, v in parse_qs(back.query).items()}
            r = await module.get(f"/signin/callback?code={q['code']}&state={q['state']}")
            assert r.status_code == 303 and r.headers["location"] == "/settings"  # noqa: PLR2004
            page = await module.get("/settings")
            assert page.status_code == 200 and "<form" in page.text  # noqa: PLR2004
            replay = await module.get(f"/signin/callback?code={q['code']}&state={q['state']}")
            assert replay.status_code == 400  # noqa: PLR2004

    asyncio.run(flow())
