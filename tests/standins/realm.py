"""Stand-in of the papaia realm for the module API: signed tokens and the key set.

Tokens are shaped like the access tokens of the core realm (security 1.2):
`typ: Bearer`, one audience, `azp`, `sid` for persons, the flat `roles` claim
with realm roles. Logout tokens follow OpenID Connect Back-Channel Logout 1.0.
The private key never leaves the test process.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from papaia_kit.authz import KeySet

ISSUER = "https://login.example.test/realms/papaia"
API = "assist-api"
BCL_EVENT = "http://schemas.openid.net/event/backchannel-logout"


class StandInRealm:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "realm-k1"

    def jwks(self) -> dict[str, Any]:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**jwk, "kid": self.kid, "alg": "RS256", "use": "sig"}]}

    def keys(self) -> KeySet:
        return KeySet.from_jwks(self.jwks())

    def sign(self, claims: dict[str, Any], *, typ: str = "JWT") -> str:
        return jwt.encode(
            claims, self.key, algorithm="RS256", headers={"kid": self.kid, "typ": typ}
        )

    def token(
        self,
        sub: str,
        *,
        roles: tuple[str, ...] = ("assist-member",),
        sid: str | None = None,
        aud: Any = API,
        azp: str = API,
        iat: int | None = None,
        lifetime: int = 300,
        **extra: Any,
    ) -> str:
        now = int(time.time()) if iat is None else iat
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "sub": sub,
            "aud": aud,
            "azp": azp,
            "typ": "Bearer",
            "iat": now,
            "exp": now + lifetime,
            "auth_time": now,
            "sid": sid or f"sid-{sub}",
            "roles": list(roles),
            "name": sub.capitalize(),
            **extra,
        }
        return self.sign({k: v for k, v in claims.items() if v is not None})

    def logout_token(
        self, *, sub: str | None, sid: str | None, aud: str = API, **change: Any
    ) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": aud,
            "iat": now,
            "exp": now + 120,
            "jti": uuid.uuid4().hex,
            "events": {BCL_EVENT: {}},
        }
        if sub is not None:
            claims["sub"] = sub
        if sid is not None:
            claims["sid"] = sid
        claims.update(change)
        claims = {k: v for k, v in claims.items() if v is not None}
        return self.sign(claims, typ="logout+jwt")


class StandInLifecycle:
    """Signs `revocations.json` as papaia-lifecycle does (Ed25519 over the exact file)."""

    def __init__(self) -> None:
        self.key = ed25519.Ed25519PrivateKey.generate()
        self.seq = 0

    def public_pem(self) -> bytes:
        return self.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)

    def document(
        self,
        entries: list[tuple[str, int]],
        *,
        issued_at: int | None = None,
        seq: int | None = None,
    ) -> tuple[bytes, bytes]:
        """(file bytes, raw signature) of one list."""
        self.seq = self.seq + 1 if seq is None else seq
        body = {
            "seq": self.seq,
            "issued_at": int(time.time()) if issued_at is None else issued_at,
            "entries": [{"sub": s, "since": since, "reason": "disabled"} for s, since in entries],
        }
        data = json.dumps(body, sort_keys=True).encode()
        return data, self.key.sign(data)
