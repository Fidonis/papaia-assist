"""The platform's security profile in Assist (ADR 0026).

`PAPAIA_SECURITY_PROFILE` of the platform is the default; `ASSIST_SECURITY_PROFILE`
may only be stricter. Under `kritis` the start is refused with settings that
weaken security: a registry or identity provider over plain HTTP, the
registry without a client certificate (mutual TLS), credentials for servers
without TLS, or the development mailbox from the environment instead of the
registry.
"""

from __future__ import annotations

import ssl
from collections.abc import Mapping

PROFILES = ("standard", "kritis")


class ProfileError(ValueError):
    """A setting the security profile does not allow; the start stops."""


def profile_of(env: Mapping[str, str]) -> str:
    platform = env.get("PAPAIA_SECURITY_PROFILE", "") or "standard"
    own = env.get("ASSIST_SECURITY_PROFILE", "") or platform
    if platform not in PROFILES or own not in PROFILES:
        raise ProfileError("unknown security profile")
    if platform == "kritis" and own != "kritis":
        raise ProfileError("the platform runs kritis, Assist too")
    return own


def allow_plaintext(env: Mapping[str, str]) -> bool:
    """Credentials for mail and calendar servers without TLS: development only."""
    return env.get("ASSIST_CONNECT_ALLOW_PLAINTEXT", "false").lower() == "true"


def registry_tls(env: Mapping[str, str]) -> ssl.SSLContext | bool:
    """How Assist reaches the registry; refuses what the profile forbids."""
    kritis = profile_of(env) == "kritis"
    url = env.get("ASSIST_CONNECT_URL", "")
    cert = env.get("ASSIST_CONNECT_CLIENT_CERT", "")
    key = env.get("ASSIST_CONNECT_CLIENT_KEY", "")
    if kritis:
        if not url:
            raise ProfileError("kritis takes mail and calendar only from the registry")
        if not url.startswith("https://"):
            raise ProfileError("kritis needs the registry over https")
        if not env.get("ASSIST_OIDC_ISSUER", "").startswith("https://"):
            raise ProfileError("kritis needs the identity provider (issuer) over https")
        if allow_plaintext(env):
            raise ProfileError("kritis allows no plain-text credentials")
        if not cert:
            raise ProfileError("kritis needs a client certificate for the registry")
    if bool(cert) != bool(key) and not kritis:
        raise ProfileError("client certificate and key belong together")
    if not url.startswith("https://"):
        return True
    # TLS 1.3 only towards the registry; with a certificate, mutual TLS.
    ctx = ssl.create_default_context(cafile=env.get("ASSIST_CONNECT_CA_FILE") or None)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    if cert:
        ctx.load_cert_chain(cert, key)
    return ctx


def service_token_allowed(env: Mapping[str, str]) -> bool:
    """May Assist fall back to its own service token without the person's grant?

    Under kritis it never does, nor where the organisation sets
    ASSIST_OWN_TOKEN_ONLY=true; then the gate (which holds the persons'
    grants) must be configured.
    """
    only = env.get("ASSIST_OWN_TOKEN_ONLY", "") or "false"
    if only not in ("true", "false"):
        raise ProfileError("ASSIST_OWN_TOKEN_ONLY must be true or false")
    if profile_of(env) != "kritis" and only == "false":
        return True
    if not env.get("ASSIST_GATE_URL", ""):
        raise ProfileError("the person's own token needs the gate (ASSIST_GATE_URL)")
    return False


KRITIS_WINDOW_H = 8
MAX_WINDOW_H = 24


def grant_window_s(env: Mapping[str, str]) -> float | None:
    """How long a person's grant for the registry lasts (ADR 0027).

    Outside kritis a grant stands until the person ends it, unless
    `ASSIST_APPROVAL_WINDOW_HOURS` sets a window. Under kritis it always ends:
    after the window (default 8 h, at most 24 h) the person confirms again by
    a tap.
    """
    raw = env.get("ASSIST_APPROVAL_WINDOW_HOURS", "")
    kritis = profile_of(env) == "kritis"
    if not raw:
        return KRITIS_WINDOW_H * 3600.0 if kritis else None
    try:
        hours = float(raw)
    except ValueError:
        raise ProfileError("ASSIST_APPROVAL_WINDOW_HOURS is not a number") from None
    if not 0 < hours <= MAX_WINDOW_H:
        raise ProfileError("ASSIST_APPROVAL_WINDOW_HOURS must be above 0 and at most 24")
    return hours * 3600.0
