"""Fixed test tokens whose sign-in time counts back from each request.

A sensitive change needs a sign-in of at most five minutes ago (ADR 0035).
An `auth_time` computed at module level is computed once, when the tests are
collected; in a slow run the sign-in is no longer fresh when the test that
needs it runs. `Aged` keeps the age of the sign-in instead, and
`AgedVerifier` turns it into `auth_time` at every request.
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Mapping

from app.api.auth import Caller, StaticVerifier


@dataclasses.dataclass(frozen=True)
class Aged:
    """The caller of a fixed token who signed in `age` seconds before each request."""

    caller: Caller
    age: int = 0


class AgedVerifier(StaticVerifier):
    """`StaticVerifier` that also takes `Aged` callers."""

    def __init__(self, tokens: Mapping[str, Caller | Aged]) -> None:
        super().__init__(
            {token: c.caller if isinstance(c, Aged) else c for token, c in tokens.items()}
        )
        self.ages = {token: c.age for token, c in tokens.items() if isinstance(c, Aged)}

    def verify(
        self, token: str, *, effect: str = "read", correlation_id: str | None = None
    ) -> Caller:
        caller = super().verify(token, effect=effect, correlation_id=correlation_id)
        age = self.ages.get(token)
        if age is None:
            return caller
        return dataclasses.replace(caller, auth_time=int(time.time()) - age)
