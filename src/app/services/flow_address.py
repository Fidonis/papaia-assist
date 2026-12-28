"""Flow's address from the platform catalog: the entry `flow.runs` (ADR 0065).

Flow offers its API to other modules only through its relay
`flow-module-relay` on the internal network `<project>-papaia-flow-modules`
(Flow ADR 0127). The core joins assist-gate, and only assist-gate, to that
network (`networks.join_addons[].network`, contract generation 17) and renders
Flow's entry `flow.runs` into `platform/services.json`. The address is taken
from there, never from a host name of the bundle; without the entry Flow is
not installed and nothing of Flow is offered (ASS-31-A4).

The entry is checked before it is used: kind `rest`, the person's token,
audience `flow`, the gate a named caller where the entry names callers, and an
address of scheme, host and port only. Scheme, host, port and path are taken
as the entry names them: the core renders the relay with https and a name its
certificate covers where the relay serves TLS (`kritis`, host
`papaia-flow-api`), and with plain http otherwise (host `flow-module-relay`).
`PAPAIA_PKI_DIR` says nothing about the relay; core 1.13 sets it on every
installation. Under `kritis` a plain address stops the start (ASS-39-A5).

The services decide at their start: the core joins the network when it starts
the assistant, so a Flow installed later needs `papaia-ctl addon start
papaia-assist` anyway.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from papaia_kit.catalog import Entry, ServicesReader

from app.security_profile import ProfileError, profile_of

ENTRY = "flow.runs"
AUDIENCE = "flow"
GATE_CLIENT = "assist-gate"
MAX_ADDRESS = 256
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PATH = re.compile(r"(?:/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)*/?")
LOG = logging.getLogger("assist.flow")


def relay_url(entry: Entry | None, *, client: str) -> str:
    """The base address of Flow's relay from the entry; empty when it cannot be used."""
    if entry is None:
        return ""
    data = entry.data
    azp = data.get("azp")
    if (
        entry.kind != "rest"
        or "person" not in (data.get("identity") or ())
        or data.get("audience") != AUDIENCE
        or (azp is not None and client not in azp)
    ):
        LOG.warning("catalog entry %s is not Flow's relay for %s", ENTRY, client)
        return ""
    address = data.get("address")
    if not isinstance(address, str) or not 0 < len(address) <= MAX_ADDRESS:
        return ""
    try:
        parts = urlsplit(address)
        port = parts.port
    except ValueError:
        return ""
    host = parts.hostname or ""
    if (
        parts.scheme not in ("http", "https")
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or port is None
        or not _HOST.fullmatch(host)
        or parts.netloc != f"{host}:{port}"
        or not _PATH.fullmatch(parts.path)
    ):
        LOG.warning("catalog entry %s has no usable address", ENTRY)
        return ""
    return f"{parts.scheme}://{host}:{port}{parts.path.rstrip('/')}"


def flow_url_from_env(env: Mapping[str, str]) -> str:
    """Flow's base address for this installation; empty without Flow.

    `ASSIST_FLOW_URL` is only for the development stack, which runs Flow
    outside the core; the add-on package never sets it.
    """
    url = env.get("ASSIST_FLOW_URL", "").strip()
    if not url:
        path = env.get("ASSIST_PLATFORM_CATALOG", "").strip()
        catalog = ServicesReader(path).get() if path else None
        url = relay_url(
            catalog.entry(ENTRY) if catalog is not None else None,
            client=env.get("ASSIST_GATE_CLIENT_ID") or GATE_CLIENT,
        )
    try:
        kritis = profile_of(env) == "kritis"
    except ProfileError as exc:
        raise SystemExit(f"PAPAIA_SECURITY_PROFILE: {exc}") from None
    if url and kritis and not url.startswith("https://"):
        raise SystemExit("ASSIST_FLOW_URL: kritis reaches Flow only over https")
    return url
