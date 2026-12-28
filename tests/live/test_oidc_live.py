"""Sign-in of the web workspace against the development Keycloak (SE-56, AR-18).

A person signs in through `assist-web`; the token carries the audience
`assist-api` and the realm roles in the flat `roles` claim, and the module's
check chain accepts it. A token of another client is refused.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from dev_identity import dev_auth

from app.api.auth import AuthError
from app.auth.client_key import assertion
from app.services.main import realm_from_env

pytestmark = [pytest.mark.live, pytest.mark.stack]


def _verifier() -> Any:
    # The module's check chain against the development realm (sign-in client assist-web).
    env = {"ASSIST_OIDC_ISSUER": ISSUER, "ASSIST_WEB_CLIENT_ID": "assist-web"}
    return realm_from_env(env)[0]


ISSUER = "http://localhost:56080/realms/papaia"
VALUES = dict(
    line.split("=", 1)
    for line in (Path(__file__).resolve().parents[2] / "docker/dev/dev-values.conf")
    .read_text()
    .splitlines()
    if "=" in line and not line.startswith("#")
)


def _token(client: str, user: str) -> str:
    token_url = f"{ISSUER}/protocol/openid-connect/token"
    r = httpx.post(
        token_url,
        data={
            "grant_type": "password",
            "username": user,
            "password": VALUES["ASSIST_DEV_USER_PASSWORD"],
            "scope": "openid",
            **assertion(dev_auth(client), client, token_url, time.time()),
        },
    )
    r.raise_for_status()
    return str(r.json()["access_token"])


@pytest.mark.req("SE-56")
def test_web_sign_in_is_accepted_with_the_api_roles() -> None:
    v = _verifier()
    erik = v.verify(_token("assist-web", "erik"))
    anna = v.verify(_token("assist-web", "anna"))
    assert erik.roles == {"assist-admin", "assist-member"}
    assert anna.roles == {"assist-member"}


@pytest.mark.req("SE-56")
def test_token_of_another_client_is_refused() -> None:
    with pytest.raises(AuthError):
        _verifier().verify(_token("assist-gate", "anna"))
