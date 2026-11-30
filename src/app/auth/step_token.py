"""Check of every exchanged step token before use (SE-02, ADR 0006).

Keycloak issues a token with several audiences when asked for several, so
the gate requests exactly one and rejects anything else.
"""

from __future__ import annotations

from collections.abc import Mapping

MAX_LIFETIME_S = 300


class StepTokenError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def _audiences(aud: object) -> list[str]:
    if isinstance(aud, str):
        return [aud]
    if isinstance(aud, list) and all(isinstance(a, str) for a in aud):
        return list(aud)
    return []


def check_step_token(
    claims: Mapping[str, object],
    *,
    issuer: str,
    target: str,
    person: str,
    gate_client: str,
    now: float,
) -> None:
    if claims.get("iss") != issuer:
        raise StepTokenError("unexpected issuer", "ASSIST-TOKEN-ISSUER")
    if _audiences(claims.get("aud")) != [target]:
        raise StepTokenError(
            "token must carry exactly the target audience", "ASSIST-TOKEN-AUDIENCE"
        )
    if claims.get("azp") != gate_client:
        raise StepTokenError("token was not issued to the gate", "ASSIST-TOKEN-PARTY")
    if claims.get("sub") != person:
        raise StepTokenError("token is not for the grant's person", "ASSIST-TOKEN-SUBJECT")
    exp, iat = claims.get("exp"), claims.get("iat")
    if not isinstance(exp, int | float) or not isinstance(iat, int | float):
        raise StepTokenError("token lacks iat or exp", "ASSIST-TOKEN-LIFETIME")
    if exp <= now:
        raise StepTokenError("token expired", "ASSIST-TOKEN-EXPIRED")
    if exp - iat > MAX_LIFETIME_S or exp - now > MAX_LIFETIME_S:
        raise StepTokenError("token lives longer than 300 s", "ASSIST-TOKEN-LIFETIME")
