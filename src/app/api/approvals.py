"""Approval by a tap (CIBA, ADR 0027): the identity provider tells assist-api.

When the gate asks a person for an approval, the identity provider calls
`/ciba/notify` with a token it signed for that person. The page "Connections"
shows the request to that person only; their answer goes back to the provider
with the same token. Requests are kept in this process for their lifetime
(two minutes): a lost request is simply asked again.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from app.auth.endpoints import back_channel

ALGORITHMS = ["RS256", "ES256", "PS256"]
NOTIFY_PATH = "/ciba/notify"
MESSAGE_MAX = 64


class ApprovalError(Exception):
    pass


@dataclass(frozen=True)
class Pending:
    id: str
    person: str
    message: str
    expires: float
    token: str = field(repr=False)


class Approvals:
    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        issuer: str,
        gate_client: str,
        clock: Callable[[], float] = time.time,
        token_url: str = "",
        jwks_url: str = "",
    ) -> None:
        self.http, self.issuer, self.gate_client = http, issuer.rstrip("/"), gate_client
        # Endpoints on the internal network; empty: the issuer's.
        self._endpoint = back_channel(issuer, token_url)
        self._jwks_url = jwks_url or f"{self._endpoint}/certs"
        self.clock = clock
        self._keys: dict[str, Any] = {}
        self._pending: dict[str, Pending] = {}

    async def _key(self, kid: str) -> Any:
        if kid not in self._keys:
            r = await self.http.get(self._jwks_url)
            r.raise_for_status()
            self._keys = {
                k["kid"]: jwt.PyJWK(k).key
                for k in r.json()["keys"]
                if "kid" in k and k.get("use", "sig") == "sig"
            }
        if kid not in self._keys:
            raise ApprovalError("unknown key")
        return self._keys[kid]

    async def receive(self, authorization: str, body: dict[str, Any]) -> Pending:
        """A notification of the provider: its token names the person."""
        raw = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
        if not raw:
            raise ApprovalError("no token")
        try:
            claims = jwt.decode(
                raw,
                await self._key(str(jwt.get_unverified_header(raw).get("kid", ""))),
                algorithms=ALGORITHMS,
                issuer=self.issuer,
                audience=self.issuer,
                options={"require": ["exp", "sub"]},
            )
        except (jwt.PyJWTError, httpx.HTTPError) as exc:
            raise ApprovalError("token not from the provider") from exc
        if claims.get("azp") != self.gate_client:
            raise ApprovalError("not a request of the gate")
        self._forget()
        message = str(body.get("binding_message", ""))[:MESSAGE_MAX]
        pending = Pending(
            secrets.token_urlsafe(16), str(claims["sub"]), message, float(claims["exp"]), raw
        )
        self._pending[pending.id] = pending
        return pending

    def _forget(self) -> None:
        now = self.clock()
        self._pending = {k: p for k, p in self._pending.items() if p.expires > now}

    def pending_of(self, person: str) -> list[Pending]:
        self._forget()
        return [p for p in self._pending.values() if p.person == person]

    async def answer(self, request_id: str, person: str, *, allow: bool) -> None:
        self._forget()
        pending = self._pending.get(request_id)
        if pending is None or pending.person != person:
            raise ApprovalError("no such request of this person")
        del self._pending[request_id]
        r = await self.http.post(
            f"{self._endpoint}/ext/ciba/auth/callback",
            headers={"Authorization": f"Bearer {pending.token}"},
            json={"status": "SUCCEED" if allow else "UNAUTHORIZED"},
        )
        if r.status_code >= httpx.codes.BAD_REQUEST:
            raise ApprovalError("the provider did not take the answer")
