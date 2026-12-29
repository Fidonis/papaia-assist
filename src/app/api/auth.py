"""Who is calling (SE-56): every request carries a token of the realm.

The verifier of the service is `app.auth.realm.RealmVerifier` (the kit's check
chain): the person is the token's `sub`, the roles come from its flat `roles`
claim. `verify` gets the effect of the request, so the allow list decides what
another module's token may do.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


class AuthError(Exception):
    """Refused sign-in; `status` 401 (no valid identity), 403 (no module role, effect)
    or 503 (sign-ins cannot be checked now)."""

    def __init__(self, message: str = "", *, status: int = 401) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Caller:
    subject: str
    roles: frozenset[str]
    # How the person is called at the identity provider; shown to the
    # administration with a request, never used for a decision.
    name: str = ""
    # When the person last signed in (`auth_time`); a sensitive change needs a
    # recent one (ADR 0035). None: the token does not say.
    auth_time: int | None = None
    # The client the token was issued to (`azp`), named in the audit rows.
    # `RealmVerifier` always sets the token's value; a fixed test token is
    # taken as one of the module's own sign-in client.
    azp: str = "assist-web"
    # The address the identity provider verified (`email` with
    # `email_verified: true`); the mail channel sends only there (F-ASS-15).
    email: str = ""


class Verifier(Protocol):
    def verify(
        self, token: str, *, effect: str = "read", correlation_id: str | None = None
    ) -> Caller: ...


class StaticVerifier:
    """Fixed tokens, for tests and stand-ins only."""

    def __init__(self, tokens: Mapping[str, Caller]) -> None:
        self.tokens = dict(tokens)

    def verify(
        self, token: str, *, effect: str = "read", correlation_id: str | None = None
    ) -> Caller:
        try:
            return self.tokens[token]
        except KeyError:
            raise AuthError("unknown token") from None
