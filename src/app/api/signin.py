"""Sign-in of the pages: authorization code flow with PKCE against Keycloak (AR-18, SE-56).

Native OIDC in the backend, as in papaia-manager. The flow state (state,
PKCE verifier, target page) lives in a short-lived cookie signed with a key of
the process. The tokens stay on the server: the session cookie of the pages
holds an opaque id of a row in the session store (app.api.sessions, ADR 0061).
The REST surface never accepts that cookie (see app.api.app).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import httpx
from papaia_kit.exchange import PrivateKeyJwt

from app.api.sessions import (
    MemorySessionRows,
    SessionError,
    SessionRows,
    TokenSet,
    WebSessions,
    session_key,
)
from app.auth.client_key import assertion

if TYPE_CHECKING:
    from app.auth.realm import BackChannelLogout

BACKCHANNEL_PATH = "/signin/backchannel-logout"
PATHS = ("/signin", "/signin/callback", "/signout", BACKCHANNEL_PATH)
FLOW_COOKIE = "assist_signin"
SESSION_COOKIE = "assist_session"
FLOW_MAX_AGE = 600
DEFAULT_PAGE = "/settings"
# The scopes of the sign-in of the pages. The realm sync gives a sign-in client no
# audience of its own and the check chain takes only tokens of the audience
# assist-api, so the sign-in asks for its exchange scope, offered as optional.
SIGN_IN_SCOPE = "openid aud-assist-api"


class SignInError(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def safe_next(target: str | None) -> str:
    """Only a path of this module: no scheme, no host, no protocol-relative form."""
    if not target or not target.startswith("/") or target.startswith(("//", "/\\")):
        return DEFAULT_PAGE
    if any(ch in target for ch in "\\\r\n"):
        return DEFAULT_PAGE
    return target


@dataclass
class WebSignIn:
    issuer: str
    client_id: str
    # private_key_jwt with the key of the client's own volume (ASS-39-A1); no secret.
    client_auth: PrivateKeyJwt = field(repr=False)
    public_url: str
    http: httpx.AsyncClient
    # Ends sessions on the identity provider's back-channel logout (PLT-29).
    backchannel: BackChannelLogout | None = None
    # Token endpoint on the internal network; empty: the issuer's.
    token_url: str = ""
    # Where the sessions live: assist-db in the stack, the process without it.
    session_rows: SessionRows = field(default_factory=MemorySessionRows)
    clock: Callable[[], float] = time.time
    _key: bytes = field(default_factory=lambda: secrets.token_bytes(32))
    sessions: WebSessions = field(init=False)

    def __post_init__(self) -> None:
        self.sessions = WebSessions(
            self.session_rows, session_key(self._key), refresh=self.refresh, clock=self.clock
        )

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_url.rstrip('/')}/signin/callback"

    @property
    def secure(self) -> bool:
        return self.public_url.startswith("https://")

    def _sign(self, payload: dict[str, str]) -> str:
        body = _b64(json.dumps(payload, sort_keys=True).encode())
        mac = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        return f"{body}.{mac}"

    def _open(self, cookie: str) -> dict[str, str]:
        body, _, mac = cookie.partition(".")
        expected = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        if not mac or not hmac.compare_digest(mac, expected):
            raise SignInError("flow cookie not signed by this process")
        padded = body + "=" * (-len(body) % 4)
        return dict(json.loads(base64.urlsafe_b64decode(padded)))

    def start(self, next_page: str | None, *, fresh: bool = False) -> tuple[str, str]:
        """URL of the sign-in page of Keycloak and the signed flow cookie.

        `fresh` asks for a new sign-in even within a running session, so the
        token's `auth_time` is now (ADR 0035).
        """
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        anew = {"prompt": "login", "max_age": "0"} if fresh else {}
        query = urlencode(
            {
                **anew,
                "client_id": self.client_id,
                "response_type": "code",
                "scope": SIGN_IN_SCOPE,
                "redirect_uri": self.redirect_uri,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        cookie = self._sign({"state": state, "verifier": verifier, "next": safe_next(next_page)})
        return f"{self.issuer}/protocol/openid-connect/auth?{query}", cookie

    @property
    def _token_endpoint(self) -> str:
        return self.token_url or f"{self.issuer}/protocol/openid-connect/token"

    @property
    def _assertion_audience(self) -> str:
        # The issuer, also when the request goes to the token endpoint on the internal
        # network: Keycloak checks the audience of a client assertion against its own
        # public addresses, never against the address a request arrived at.
        return self.issuer.rstrip("/")

    async def finish(self, cookie: str | None, state: str, code: str) -> tuple[TokenSet, str]:
        """The provider's tokens and the page to return to."""
        if not cookie:
            raise SignInError("no flow cookie")
        flow = self._open(cookie)
        if not hmac.compare_digest(flow.get("state", ""), state):
            raise SignInError("state does not match")
        endpoint = self._token_endpoint
        r = await self.http.post(
            endpoint,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": flow["verifier"],
                **assertion(
                    self.client_auth, self.client_id, self._assertion_audience, time.time()
                ),
            },
        )
        if r.status_code != 200:  # noqa: PLR2004
            raise SignInError(f"token endpoint answered {r.status_code}")
        try:
            tokens = TokenSet.from_response(r.json())
        except (SessionError, ValueError) as exc:
            raise SignInError("token endpoint answered no usable tokens") from exc
        return tokens, safe_next(flow["next"])

    async def refresh(self, refresh_token: str) -> TokenSet:
        """New tokens for a session; SessionError when the provider refuses (account
        disabled, session ended)."""
        try:
            endpoint = self._token_endpoint
            r = await self.http.post(
                endpoint,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    **assertion(
                        self.client_auth, self.client_id, self._assertion_audience, time.time()
                    ),
                },
            )
        except httpx.HTTPError as exc:
            raise SessionError("token endpoint not reached") from exc
        if r.status_code != 200:  # noqa: PLR2004
            raise SessionError(f"token endpoint answered {r.status_code}")
        try:
            return TokenSet.from_response(r.json())
        except ValueError as exc:
            raise SessionError("token endpoint answered no JSON") from exc

    def signout_url(self, id_token: str = "") -> str:
        """The provider's end of the session.

        With the id token the provider ends the session without asking and
        returns here; without it, it asks the person first.
        """
        params = {"client_id": self.client_id}
        if id_token:
            params = {
                "id_token_hint": id_token,
                "post_logout_redirect_uri": f"{self.public_url.rstrip('/')}/",
            }
        return f"{self.issuer}/protocol/openid-connect/logout?{urlencode(params)}"
