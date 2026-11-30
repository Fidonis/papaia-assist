"""Network check of the profile `assist` for `assist doctor --network` (OP-02).

- The reader sits only on internal networks. Each of them it shares either
  with LiteLLM alone or with assist-core alone, which sends it the text to
  read (ASS-35-A1); never with both, never with anything else.
- Every other service of the module sits on internal networks; the only way
  out is the network `flow-egress` with its target list (Flow ADR 0021).
- No service of the module publishes a port to all addresses.
- A service with `network_mode: none` has no network; any other `network_mode`
  (host, bridge, another container's stack) is reported as a way out.
"""

from __future__ import annotations

from typing import Any

READER = "assist-reader"
LITELLM = "litellm"
CALLER = "assist-core"
# The peers the reader may have on one network: the model gateway, or its caller.
READER_PEERS = (frozenset({LITELLM}), frozenset({CALLER}))
EGRESS = "flow-egress"
MODULE_PREFIX = ("assist-",)


def _networks(svc: dict[str, Any]) -> list[str]:
    if "network_mode" in svc:
        return []
    nets = svc.get("networks", ["default"])
    return list(nets) if isinstance(nets, list) else list(dict(nets))


def check_network(compose: dict[str, Any]) -> list[str]:
    services: dict[str, Any] = compose.get("services", {})
    networks: dict[str, Any] = compose.get("networks", {}) or {}
    internal = {
        n for n, spec in networks.items() if isinstance(spec, dict) and spec.get("internal")
    }
    errors = []
    members: dict[str, set[str]] = {}
    for name, svc in services.items():
        for n in _networks(svc):
            members.setdefault(n, set()).add(name)
    for name, svc in services.items():
        if not name.startswith(MODULE_PREFIX):
            continue
        mode = svc.get("network_mode")
        if mode is not None and mode != "none":
            errors.append(f"{name}: network_mode {mode} leads outside")
        for n in _networks(svc):
            if name == READER:
                if n not in internal:
                    errors.append(f"{name}: network {n} is not internal")
                others = members.get(n, set()) - {READER}
                if others and not any(others <= peers for peers in READER_PEERS):
                    errors.append(f"{name}: network {n} shared with {sorted(others)}")
            elif n not in internal and n != EGRESS:
                errors.append(f"{name}: network {n} leads outside without {EGRESS}")
        if name == READER:
            # One network to its caller; the other one is the model gateway's alone.
            called = [n for n in _networks(svc) if CALLER in members.get(n, set())]
            if len(called) > 1:
                errors.append(f"{name}: {CALLER} on more than one network {sorted(called)}")
        for port in svc.get("ports", []) or []:
            if not str(port).startswith("127.0.0.1:"):
                errors.append(f"{name}: port {port} published to all addresses")
    return errors
