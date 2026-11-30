"""The pages' session lives on the server behind an opaque id (ASS-03, ASS-02; ADR 0061).

The browser holds a random id of 256 bits and nothing else; the access, refresh
and id tokens stay sealed in the session store. The id rotates on every sign-in
and on every refresh; sign-out, the provider's end of the session and the end
of its lifetime delete the row. Keycloak is a stand-in (token endpoint over a
mock transport); the store of assist-db is proven in
`tests/guarantee/test_web_sessions_live.py`.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from standins.keycloak import client_auth

from app.api.app import create_app
from app.api.auth import AuthError, Caller
from app.api.sessions import SESSION_ID, MemorySessionRows, digest
from app.api.signin import SESSION_COOKIE, WebSignIn
from app.api.state import Installation
from app.auth.audit import AuditLog

ISSUER = "http://kc/realms/papaia"
PUBLIC = "http://localhost:56500"
ID_COOKIE = "assist_id"


def _b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def _jwt(claims: dict[str, Any]) -> str:
    """A token shaped as the provider's; the stand-in verifier below decides on it."""
    return f"{_b64({'alg': 'RS256'})}.{_b64(claims)}.c2lnbmF0dXJl"


@dataclass
class Clock:
    now: float = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Provider:
    """Token endpoint of the identity provider: codes, refresh tokens and disabled accounts."""

    clock: Clock
    issued: dict[str, Caller] = field(default_factory=dict)
    born: dict[str, float] = field(default_factory=dict)
    refresh_tokens: dict[str, str] = field(default_factory=dict)
    disabled: set[str] = field(default_factory=set)
    seen: list[dict[str, str]] = field(default_factory=list)
    n: int = 0

    def _tokens(self, sub: str) -> dict[str, Any]:
        self.n += 1
        access = _jwt({"sub": sub, "sid": f"sid-{sub}", "n": self.n})
        refresh = f"rt-{sub}-{self.n}"
        self.issued[access] = Caller(sub, frozenset({"assist-member"}))
        self.born[access] = self.clock.now
        self.refresh_tokens[refresh] = sub
        return {
            "access_token": access,
            "expires_in": 300,
            "refresh_token": refresh,
            "refresh_expires_in": 1800,
            "id_token": f"idt-{sub}-{self.n}",
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.seen.append(form)
        if form.get("grant_type") == "authorization_code":
            sub = {"code-anna": "anna", "code-ben": "ben"}.get(form.get("code", ""))
            if sub is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json=self._tokens(sub))
        if form.get("grant_type") == "refresh_token":
            sub = self.refresh_tokens.pop(form.get("refresh_token", ""), None)
            if sub is None or sub in self.disabled:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json=self._tokens(sub))
        return httpx.Response(400, json={"error": "unsupported_grant_type"})


class ExpiringVerifier:
    """Accepts what the provider issued, for 300 seconds of the test clock."""

    def __init__(self, provider: Provider) -> None:
        self.provider = provider

    def verify(
        self, token: str, *, effect: str = "read", correlation_id: str | None = None
    ) -> Caller:
        caller = self.provider.issued.get(token)
        if caller is None:
            raise AuthError("unknown token")
        born = self.provider.born.get(token, self.provider.clock.now)
        if self.provider.clock.now - born > 300:  # noqa: PLR2004
            raise AuthError("token expired")
        return caller


@dataclass
class Stack:
    app: FastAPI
    provider: Provider
    clock: Clock
    rows: MemorySessionRows
    audit: list[dict[str, Any]]


def _stack() -> Stack:
    clock = Clock()
    provider = Provider(clock)
    rows = MemorySessionRows()
    audit: list[dict[str, Any]] = []
    signin = WebSignIn(
        issuer=ISSUER,
        client_id="assist-api",
        client_auth=client_auth(),
        public_url=PUBLIC,
        http=httpx.AsyncClient(transport=httpx.MockTransport(provider.handle)),
        session_rows=rows,
        clock=clock,
    )
    verifier = ExpiringVerifier(provider)
    state = Installation(audit=AuditLog(emit=audit.append))
    return Stack(create_app(state, verifier, signin=signin), provider, clock, rows, audit)


def run(stack: Stack, steps: Callable[[httpx.AsyncClient], Awaitable[Any]]) -> Any:
    async def go() -> Any:
        transport = httpx.ASGITransport(app=stack.app)
        async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as c:
            return await steps(c)

    return asyncio.run(go())


async def sign_in(c: httpx.AsyncClient, code: str = "code-anna") -> httpx.Response:
    r = await c.get("/signin?next=/settings")
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    return await c.get(f"/signin/callback?code={code}&state={q['state']}")


def _session_cookie(r: httpx.Response) -> str:
    for line in r.headers.get_list("set-cookie"):
        name, _, rest = line.partition("=")
        if name == SESSION_COOKIE:
            return rest.split(";", 1)[0]
    raise AssertionError("no session cookie")


def _tokens_of(provider: Provider) -> list[str]:
    out = list(provider.issued) + list(provider.refresh_tokens)
    out += [f"idt-{s}-{n}" for s in ("anna", "ben") for n in range(1, provider.n + 1)]
    return out


@pytest.mark.req("AR-18", "SE-56")
def test_the_cookie_holds_an_opaque_id_and_never_a_token() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        r = await sign_in(c)
        assert r.status_code == 303  # noqa: PLR2004
        sid = _session_cookie(r)
        assert SESSION_ID.fullmatch(sid)
        # 32 random bytes, base64url without padding.
        assert len(base64.urlsafe_b64decode(sid + "=")) == 32  # noqa: PLR2004
        jar = " ".join(r.headers.get_list("set-cookie"))
        for token in _tokens_of(s.provider):
            assert token not in jar and token.split(".")[1 if "." in token else 0] not in jar
        # The id token stays on the server as well: no cookie carries it.
        assert ID_COOKIE not in jar
        line = next(x for x in r.headers.get_list("set-cookie") if x.startswith(SESSION_COOKIE))
        assert "httponly" in line.lower() and "samesite=lax" in line.lower()
        assert (await c.get("/settings")).status_code == 200  # noqa: PLR2004

    run(s, steps)


@pytest.mark.req("AR-18", "SE-56")
def test_the_store_holds_a_digest_of_the_id_and_sealed_tokens_only() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        sid = _session_cookie(await sign_in(c))
        [row] = s.rows.rows.values()
        assert row.id_hash == digest(sid) and sid not in repr(row)
        assert row.person_ref == digest("anna") and "anna" not in row.person_ref
        stored = repr(row).encode() + row.sealed.ciphertext + row.sealed.wrapped_key
        for token in _tokens_of(s.provider):
            assert token.encode() not in stored

    run(s, steps)


@pytest.mark.req("AR-18", "SE-02")
def test_a_sealed_row_does_not_open_under_another_id() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        sid = _session_cookie(await sign_in(c))
        c.cookies.clear()
        # Someone with write access to the store moves the row to an id they know.
        other = "A" * 43
        row = s.rows.rows.pop(digest(sid))
        s.rows.rows[digest(other)] = type(row)(**{**row.__dict__, "id_hash": digest(other)})
        c.cookies.set(SESSION_COOKIE, other)
        assert (await c.get("/settings")).status_code == 303  # noqa: PLR2004
        assert not s.rows.rows

    run(s, steps)


@pytest.mark.req("AR-18", "SE-56")
def test_every_sign_in_draws_a_new_id_and_ends_the_one_before() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        first = _session_cookie(await sign_in(c))
        second = _session_cookie(await sign_in(c))
        assert first != second
        assert set(s.rows.rows) == {digest(second)}
        c.cookies.clear()
        c.cookies.set(SESSION_COOKIE, first)
        assert (await c.get("/settings")).status_code == 303  # noqa: PLR2004

    run(s, steps)


@pytest.mark.req("AR-18", "SE-56")
def test_a_refresh_rotates_the_id_and_a_stolen_old_id_is_refused() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        old = _session_cookie(await sign_in(c))
        s.clock.now += 290  # within the last 30 seconds of the access token
        r = await c.get("/settings")
        assert r.status_code == 200  # noqa: PLR2004
        new = _session_cookie(r)
        assert new != old and SESSION_ID.fullmatch(new)
        assert [f["grant_type"] for f in s.provider.seen] == ["authorization_code", "refresh_token"]
        assert set(s.rows.rows) == {digest(new)}
        # The thief replays the old id from another browser.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=s.app), base_url=PUBLIC
        ) as thief:
            thief.cookies.set(SESSION_COOKIE, old)
            assert (await thief.get("/settings")).status_code == 303  # noqa: PLR2004
        # The rotated id keeps working past the first token's lifetime.
        s.clock.now += 120
        r = await c.get("/settings")
        assert r.status_code == 200  # noqa: PLR2004

    run(s, steps)


@pytest.mark.req("AR-18", "SE-02")
def test_a_disabled_account_loses_its_session_at_the_next_refresh() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        await sign_in(c)
        s.provider.disabled.add("anna")
        s.clock.now += 300
        r = await c.get("/settings")
        assert r.status_code == 303 and r.headers["location"].startswith("/signin")  # noqa: PLR2004
        assert not s.rows.rows

    run(s, steps)


@pytest.mark.req("AR-18", "SE-56")
def test_sign_out_deletes_the_row_and_hints_the_provider_from_the_server() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        sid = _session_cookie(await sign_in(c))
        r = await c.get("/signout")
        out = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        assert out["id_token_hint"] == "idt-anna-1"
        assert not s.rows.rows
        assert 'assist_session=""' in " ".join(r.headers.get_list("set-cookie"))
        c.cookies.set(SESSION_COOKIE, sid)
        assert (await c.get("/settings")).status_code == 303  # noqa: PLR2004

    run(s, steps)


@pytest.mark.req("AR-18", "SE-02")
def test_the_providers_end_of_a_session_deletes_its_rows() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        await sign_in(c)
        sessions = s.app.state.signin.sessions
        assert await sessions.end_provider_session(sub="ben", sid=None) == 0
        assert len(s.rows.rows) == 1
        assert await sessions.end_provider_session(sub="anna", sid="sid-anna")
        assert not s.rows.rows
        await sign_in(c)
        assert await sessions.end_provider_session(sub="anna", sid=None)
        assert not s.rows.rows
        assert (await c.get("/settings")).status_code == 303  # noqa: PLR2004

    run(s, steps)


@pytest.mark.req("AR-18", "SE-02")
def test_expired_rows_are_refused_and_purged() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        old = _session_cookie(await sign_in(c, "code-ben"))
        s.clock.now += 1801
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=s.app), base_url=PUBLIC
        ) as stale:
            stale.cookies.set(SESSION_COOKIE, old)
            assert (await stale.get("/settings")).status_code == 303  # noqa: PLR2004
        assert digest(old) not in s.rows.rows
        await sign_in(c, "code-ben")
        s.clock.now += 1801
        # The next sign-in of anyone, in another browser, purges what expired meanwhile.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=s.app), base_url=PUBLIC
        ) as other:
            await sign_in(other)
        assert [r.person_ref for r in s.rows.rows.values()] == [digest("anna")]
        purged = [r for r in s.audit if r.get("operation") == "session_purge"]
        assert purged and purged[-1]["detail"] == {"objects": ["web_sessions"], "count": 1}

    run(s, steps)


@pytest.mark.req("SE-56")
@pytest.mark.parametrize(
    "value", ["", "x" * 42, "x" * 44, "x" * 4096, "A" * 42 + "=", "A" * 42 + "ä"]
)
def test_a_malformed_id_is_refused_without_a_lookup(value: str) -> None:
    s = _stack()
    looked: list[str] = []
    real_get = s.rows.get

    async def spy(id_hash: str) -> Any:
        looked.append(id_hash)
        return await real_get(id_hash)

    s.rows.get = spy  # type: ignore[method-assign]

    async def steps(c: httpx.AsyncClient) -> None:
        jar = f"{SESSION_COOKIE}={value}".encode()
        r = await c.get("/settings", headers={b"Cookie": jar})
        assert r.status_code == 303  # noqa: PLR2004
        assert looked == []

    run(s, steps)


@pytest.mark.req("SE-56", "AR-10")
def test_a_cookie_is_never_taken_as_a_token() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        await sign_in(c)
        [token] = s.provider.issued
        c.cookies.clear()
        c.cookies.set(SESSION_COOKIE, token)
        assert (await c.get("/settings")).status_code == 303  # noqa: PLR2004

    run(s, steps)


@pytest.mark.req("SE-56")
def test_without_sign_in_configured_a_session_cookie_signs_nobody_in() -> None:
    verifier = ExpiringVerifier(Provider(Clock()))
    verifier.provider.issued["tok-anna"] = Caller("anna", frozenset({"assist-member"}))
    app = create_app(Installation(), verifier)

    async def steps(c: httpx.AsyncClient) -> None:
        r = await c.get("/settings", headers={"Cookie": f"{SESSION_COOKIE}=tok-anna"})
        assert r.status_code == 401  # noqa: PLR2004

    async def go() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as c:
            await steps(c)

    asyncio.run(go())


@pytest.mark.req("AR-18", "SE-56")
def test_each_change_of_a_session_leaves_one_audit_row_without_a_token() -> None:
    s = _stack()

    async def steps(c: httpx.AsyncClient) -> None:
        await sign_in(c)
        s.clock.now += 290
        await c.get("/settings")
        await c.get("/signout")

    run(s, steps)
    ops = [(r["operation"], r["effect"], r["sub"]) for r in s.audit if r.get("operation")]
    assert ops == [
        ("session_start", "write", "anna"),
        ("session_refresh", "write", "anna"),
        ("session_end", "delete", "anna"),
    ]
    text = json.dumps(s.audit)
    for token in _tokens_of(s.provider):
        assert token not in text
    assert all(r["correlation_id"] for r in s.audit)
