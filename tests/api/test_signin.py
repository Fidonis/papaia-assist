"""Sign-in of the pages with the authorization code flow and PKCE (AR-18, SE-56).

Keycloak is a stand-in here (token endpoint over a mock transport); the live
flow is in tests/live/test_signin_live.py.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import papaia_kit
import pytest
from fastapi import FastAPI
from papaia_kit.names import exchange_scope
from standins.keycloak import client_auth

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.signin import WebSignIn
from app.api.state import Installation
from app.auth.realm import AUDIENCE

ISSUER = "http://kc/realms/papaia"
PUBLIC = "http://localhost:56500"


def _b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


# Shaped as the provider's access token; the stand-in verifier decides on it.
TOKEN = f"{_b64({'alg': 'RS256'})}.{_b64({'sub': 'anna', 'sid': 'sid-1'})}.c2ln"


def _app(seen: list[dict[str, Any]]) -> FastAPI:
    def token_endpoint(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        seen.append({k: v[0] for k, v in form.items()})
        if form.get("code") != ["good-code"]:
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(
            200, json={"access_token": TOKEN, "expires_in": 300, "id_token": "idt-anna"}
        )

    signin = WebSignIn(
        issuer=ISSUER,
        client_id="assist-web",
        client_auth=client_auth(),
        public_url=PUBLIC,
        http=httpx.AsyncClient(transport=httpx.MockTransport(token_endpoint)),
    )
    verifier = StaticVerifier({TOKEN: Caller("anna", frozenset({"assist-member"}))})
    return create_app(Installation(), verifier, signin=signin)


async def _go(app: FastAPI, steps: Any) -> Any:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as c:
        return await steps(c)


async def signed_in(c: httpx.AsyncClient) -> None:
    r = await c.get("/signin")
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    r = await c.get(f"/signin/callback?code=good-code&state={q['state']}")
    assert r.status_code == 303  # noqa: PLR2004


def run(app: FastAPI, steps: Any) -> Any:
    import asyncio  # noqa: PLC0415

    return asyncio.run(_go(app, steps))


@pytest.mark.req("AR-18", "SE-56")
def test_page_without_session_leads_to_sign_in_with_pkce() -> None:
    seen: list[dict[str, Any]] = []

    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/settings")
        assert r.status_code == 303 and r.headers["location"] == "/signin?next=%2Fsettings"
        r = await c.get("/signin?next=/settings")
        assert r.status_code == 303
        url = urlsplit(r.headers["location"])
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        assert f"{url.scheme}://{url.netloc}{url.path}" == f"{ISSUER}/protocol/openid-connect/auth"
        assert q["client_id"] == "assist-web" and q["response_type"] == "code"
        assert q["redirect_uri"] == f"{PUBLIC}/signin/callback"
        assert q["code_challenge_method"] == "S256" and len(q["state"]) >= 32  # noqa: PLR2004
        assert "assist_signin" in r.headers["set-cookie"]
        assert "httponly" in r.headers["set-cookie"].lower()

    run(_app(seen), steps)


@pytest.mark.req("AR-18", "SE-56")
def test_sign_in_asks_for_the_audience_the_check_chain_takes() -> None:
    # The realm sync gives the sign-in client no audience of its own; without the
    # exchange scope the page token has no `aud` and the check chain refuses it.
    seen: list[dict[str, Any]] = []

    async def steps(c: httpx.AsyncClient) -> None:
        for path in ("/signin", "/signin?fresh=1"):
            r = await c.get(path)
            assert r.status_code == 303  # noqa: PLR2004
            q = parse_qs(urlsplit(r.headers["location"]).query)
            assert q["scope"] == [f"openid {exchange_scope(AUDIENCE)}"]

    run(_app(seen), steps)


@pytest.mark.req("AR-18", "SE-56")
def test_callback_with_the_right_state_sets_the_session() -> None:
    seen: list[dict[str, Any]] = []

    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/signin?next=/transparency")
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        r = await c.get(f"/signin/callback?code=good-code&state={q['state']}")
        assert r.status_code == 303 and r.headers["location"] == "/transparency"
        cookie = " ".join(r.headers.get_list("set-cookie")).lower()
        # The cookie holds the session's opaque id, never the token (ADR 0061).
        assert "assist_session=" in cookie and "httponly" in cookie
        assert TOKEN.lower() not in cookie and "idt-anna" not in cookie
        assert "samesite=lax" in cookie
        verifier = seen[0]["code_verifier"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        assert challenge.decode().rstrip("=") == q["code_challenge"]
        assert (await c.get("/transparency")).status_code == 200  # noqa: PLR2004

    run(_app(seen), steps)


@pytest.mark.req("SE-56")
@pytest.mark.parametrize("case", ["wrong_state", "no_cookie", "bad_code"])
def test_callback_is_refused_without_its_state_or_with_a_bad_code(case: str) -> None:
    seen: list[dict[str, Any]] = []

    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/signin")
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        state, code = q["state"], "good-code"
        if case == "wrong_state":
            state = "x" * 43
        if case == "no_cookie":
            c.cookies.clear()
        if case == "bad_code":
            code = "stolen"
        r = await c.get(f"/signin/callback?code={code}&state={state}")
        assert r.status_code == 400 and "assist_session" not in r.headers.get("set-cookie", "")  # noqa: PLR2004

    run(_app(seen), steps)


@pytest.mark.req("SE-56")
@pytest.mark.parametrize("target", ["https://evil.example/", "//evil.example/x", "/\\evil"])
def test_no_redirect_outside_the_module(target: str) -> None:
    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/signin", params={"next": target})
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        r = await c.get(f"/signin/callback?code=good-code&state={q['state']}")
        assert r.headers["location"] == "/settings"

    run(_app([]), steps)


@pytest.mark.req("SE-56")
def test_rest_surface_still_needs_a_bearer_token() -> None:
    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/api/v1/assistants")
        assert r.status_code == 401  # noqa: PLR2004
        await signed_in(c)
        assert (await c.get("/api/v1/assistants")).status_code == 401  # noqa: PLR2004

    run(_app([]), steps)


@pytest.mark.req("SE-56")
def test_without_sign_in_configured_pages_answer_401() -> None:
    app = create_app(Installation(), StaticVerifier({}))

    async def steps(c: httpx.AsyncClient) -> None:
        assert (await c.get("/settings")).status_code == 401  # noqa: PLR2004
        assert (await c.get("/signin")).status_code == 401  # noqa: PLR2004

    run(app, steps)


@pytest.mark.req("AR-18")
def test_root_is_the_overview_behind_the_sign_in() -> None:
    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/")
        assert r.headers["location"] == "/signin?next=%2F"
        await signed_in(c)
        r = await c.get("/")
        assert r.status_code == 200 and 'href="/chat"' in r.text  # noqa: PLR2004

    run(_app([]), steps)


@pytest.mark.req("AR-18", "SE-56")
def test_assets_are_served_after_sign_in_only() -> None:
    async def steps(c: httpx.AsyncClient) -> None:
        kit = f"/_kit/{papaia_kit.__version__}"
        assert (await c.get("/static/assist.css")).status_code == 303  # noqa: PLR2004
        assert (await c.get(f"{kit}/css/papaia-kit.css")).status_code == 303  # noqa: PLR2004
        await signed_in(c)
        for path in (
            "/static/assist.css",
            "/static/chat.js",
            f"{kit}/css/papaia-kit.css",
            f"{kit}/js/shell.js",
            f"{kit}/icons/sprite.svg",
        ):
            r = await c.get(path)
            assert r.status_code == 200 and len(r.content) > 1000, path  # noqa: PLR2004
        assert (await c.get("/static/../app/api/app.py")).status_code == 404  # noqa: PLR2004

    run(_app([]), steps)


@pytest.mark.req("SE-56")
def test_a_signed_in_page_hands_out_the_form_token_and_a_form_works_with_it() -> None:
    async def steps(c: httpx.AsyncClient) -> None:
        await signed_in(c)
        page = await c.get("/settings")
        token = page.cookies.get("assist_csrf")
        assert token and len(token) >= 32  # noqa: PLR2004
        assert f'value="{token}"' in page.text  # the form carries it
        r = await c.post("/settings", data={"csrf": token, "learning_mode": "off"})
        assert r.status_code == 303  # noqa: PLR2004
        again = await c.get("/settings")
        assert "assist_csrf" not in again.cookies  # kept, not replaced

    run(_app([]), steps)


@pytest.mark.req("SE-56")
def test_a_form_without_the_token_of_the_session_is_refused() -> None:
    async def steps(c: httpx.AsyncClient) -> None:
        await signed_in(c)
        await c.get("/settings")
        r = await c.post("/settings", data={"csrf": "guessed", "learning_mode": "off"})
        assert r.status_code == 403  # noqa: PLR2004

    run(_app([]), steps)


@pytest.mark.req("SE-56")
def test_sign_out_ends_the_session_at_the_identity_provider_without_a_question() -> None:
    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/signin?next=/settings")
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        r = await c.get(f"/signin/callback?code=good-code&state={q['state']}")
        cookies = " ".join(r.headers.get_list("set-cookie")).lower()
        # The id token is kept on the server for the sign-out, never in a cookie.
        assert "idt-anna" not in cookies and "assist_id" not in cookies
        r = await c.get("/signout")
        assert r.status_code == 303
        url = urlsplit(r.headers["location"])
        out = {k: v[0] for k, v in parse_qs(url.query).items()}
        assert url.path.endswith("/protocol/openid-connect/logout")
        # With the hint the provider ends the session at once; the next
        # person at this browser is asked for a password.
        assert out["id_token_hint"] == "idt-anna"
        assert out["post_logout_redirect_uri"] == f"{PUBLIC}/"
        gone = " ".join(r.headers.get_list("set-cookie")).lower()
        assert 'assist_session=""' in gone
        assert (await c.get("/settings")).status_code == 303  # noqa: PLR2004

    run(_app([]), steps)


@pytest.mark.req("SE-56")
def test_sign_out_without_a_kept_id_token_still_leads_to_the_provider() -> None:
    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/signout")
        out = parse_qs(urlsplit(r.headers["location"]).query)
        assert out == {"client_id": ["assist-web"]}

    run(_app([]), steps)
