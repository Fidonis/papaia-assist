"""The person grants Assist to use the registry with their own sign-in (ADR 0027).

Authorization code with PKCE for the client `assist-gate`, scope
`offline_access`: the identity provider asks the person, and the code goes to
the gate, which alone redeems it with its secret and keeps the grant sealed.
The flow state (state, verifier, person) lives in a short-lived cookie signed
with a key of the process, as in the sign-in of the pages.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlencode

from app.auth.registry_grant import GRANT_SCOPE

COOKIE = "assist_grant"
MAX_AGE = 600
CALLBACK = "/connections/grant/callback"


class GrantFlowError(Exception):
    pass


class Gate(Protocol):
    async def granted(self, person: str) -> bool: ...

    async def grant(self, person: str, code: str, verifier: str, redirect_uri: str) -> None: ...

    async def revoke(self, person: str) -> None: ...


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


@dataclass
class GrantFlow:
    gate: Gate
    issuer: str
    client_id: str
    public_url: str
    _key: bytes = field(default_factory=lambda: secrets.token_bytes(32))

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_url.rstrip('/')}{CALLBACK}"

    @property
    def secure(self) -> bool:
        return self.public_url.startswith("https://")

    def _mac(self, body: str) -> str:
        return _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())

    def start(self, person: str) -> tuple[str, str]:
        """URL of the identity provider's consent and the signed flow cookie."""
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        query = urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "scope": GRANT_SCOPE,
                "redirect_uri": self.redirect_uri,
                "state": state,
                "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
                "code_challenge_method": "S256",
            }
        )
        body = _b64(json.dumps({"s": state, "v": verifier, "p": person}).encode())
        return f"{self.issuer.rstrip('/')}/protocol/openid-connect/auth?{query}", (
            f"{body}.{self._mac(body)}"
        )

    async def finish(self, cookie: str | None, state: str, code: str, person: str) -> None:
        if not cookie or not code:
            raise GrantFlowError("no flow")
        body, _, mac = cookie.partition(".")
        if not mac or not hmac.compare_digest(mac, self._mac(body)):
            raise GrantFlowError("flow cookie not signed by this process")
        flow = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if not hmac.compare_digest(str(flow.get("s", "")), state) or flow.get("p") != person:
            raise GrantFlowError("state or person does not match")
        await self.gate.grant(person, code, str(flow["v"]), self.redirect_uri)
