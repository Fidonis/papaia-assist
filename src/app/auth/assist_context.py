"""The signed context of a call from assist-gate to a server of the suite (ADR 0006, ADR 0036).

Next to the person's token for exactly one audience the gate sends
`X-Papaia-Assist-Context`: a compact JWS (ES256, `typ`
`papaia-assist-context+jwt`, `kid` the key's thumbprint) that names the acting
assistant, binds itself to the token (`ty_tok`, SHA-256 of the bearer) and
states the room. A group room carries its members (`ty_participants`): the
count, and up to `MAX_LISTED_MEMBERS` members the person id of each of them,
the person's own included. Every request gets its own assertion with a new
`jti`, valid 60 seconds: servers accept each one once.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from app.core.platform_tools import MAX_LISTED_MEMBERS, RoomContext

HEADER = "X-Papaia-Assist-Context"
TYPE = "papaia-assist-context+jwt"
LIFETIME_S = 60
ASSISTANT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


class ContextError(ValueError):
    """The context cannot be signed (no key, or an assistant id that does not fit)."""


def token_hash(bearer: str) -> str:
    """`ty_tok`: base64url without padding of SHA-256 over the bearer string."""
    digest = hashlib.sha256(bearer.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def participants(room: RoomContext, person_id: str | None) -> dict[str, Any] | None:
    """`ty_participants` of a group room, or None.

    Without the person's own id there is no list a server would accept; the
    claim is then left out and the room counts as one the server cannot
    evaluate (public content only).
    """
    if room.kind != "group":
        return None
    if room.count > MAX_LISTED_MEMBERS:
        return {"count": room.count}
    if not person_id:
        return None
    ids = [person_id, *(o for o in room.others if o != person_id)]
    return {"count": len(ids), "person_ids": ids}


class ContextSigner:
    """Signs the context with the gate's own EC P-256 key."""

    def __init__(
        self,
        key: ec.EllipticCurvePrivateKey,
        issuer: str,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not isinstance(key.curve, ec.SECP256R1):
            raise ContextError("the context key must be an EC key on P-256")
        if not issuer:
            raise ContextError("the context needs an issuer")
        self.key, self.issuer, self.clock = key, issuer, clock
        public = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
        self._public = {k: public[k] for k in ("kty", "crv", "x", "y")}
        # RFC 7638: the thumbprint over the required members in lexical order.
        canonical = json.dumps(self._public, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode()).digest()
        self.kid = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    @classmethod
    def from_file(cls, path: str, issuer: str) -> ContextSigner:
        try:
            key = load_pem_private_key(Path(path).read_bytes(), password=None)
        except (OSError, ValueError, TypeError) as exc:
            raise ContextError(f"the context key cannot be read: {exc}") from None
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise ContextError("the context key must be an EC key on P-256")
        return cls(key, issuer)

    def jwks(self) -> dict[str, Any]:
        """The public key set servers check the context with."""
        return {"keys": [{**self._public, "kid": self.kid, "use": "sig", "alg": "ES256"}]}

    def sign(
        self,
        *,
        audience: str,
        bearer: str,
        claims: Mapping[str, Any],
        assistant: str,
        room: RoomContext,
    ) -> str:
        """One assertion for one request with `bearer` to the server of `audience`.

        `claims` are those of `bearer` as the gate checked them against the provider's
        keys when it got the token; the bearer itself is never read here.
        """
        if not ASSISTANT.match(assistant):
            raise ContextError("the assistant id does not fit the context")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject:
            raise ContextError("the token names no person")
        now = int(self.clock())
        body: dict[str, Any] = {
            "iss": self.issuer,
            "aud": audience,
            "sub": subject,
            "act": {"sub": f"assist:{assistant}"},
            "ty_tok": token_hash(bearer),
            "ty_room": room.kind,
            "iat": now,
            "exp": now + LIFETIME_S,
            "jti": uuid.uuid4().hex,
        }
        person_id = claims.get("person_id")
        listed = participants(room, person_id if isinstance(person_id, str) else None)
        if listed is not None:
            body["ty_participants"] = listed
        return jwt.encode(body, self.key, algorithm="ES256", headers={"typ": TYPE, "kid": self.kid})

    def headers(
        self,
        *,
        audience: str,
        bearer: str,
        claims: Mapping[str, Any],
        assistant: str,
        room: RoomContext,
    ) -> Mapping[str, str]:
        return {
            HEADER: self.sign(
                audience=audience, bearer=bearer, claims=claims, assistant=assistant, room=room
            )
        }
