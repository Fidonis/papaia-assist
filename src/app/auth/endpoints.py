"""Where a service of Assistant reaches the identity provider (AR-08).

The issuer is the address of the browser. A container may not reach it, for
example when the name leads to the machine of the person. The core names the
token endpoint on the internal network (`ASSIST_OIDC_TOKEN_URL`); every other
endpoint a service calls lies beside it. Pages the browser opens (sign-in,
grant, sign-out) and what is checked in a token stay with the issuer.
"""

from __future__ import annotations

_TOKEN = "/token"  # noqa: S105 - a path


def back_channel(issuer: str, token_url: str = "") -> str:
    """The base of the endpoints for calls of a service, without a slash at the end."""
    if token_url.endswith(_TOKEN):
        return token_url.removesuffix(_TOKEN)
    return f"{issuer.rstrip('/')}/protocol/openid-connect"
