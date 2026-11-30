"""Assistants as entries of the knowledge map (FA-45, AR-11).

Proposal knowledge-map 0001 is not accepted: the entries are produced here,
but only handed to the map when `ASSIST_KM_PROVIDER` is switched on.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

SWITCH = "ASSIST_KM_PROVIDER"


def enabled(env: Mapping[str, str] | None = None) -> bool:
    return (env if env is not None else os.environ).get(SWITCH, "off") == "on"


def entry(
    assistant: str, *, display: str, topics: list[str], roles: list[str], endpoint: str
) -> dict[str, Any]:
    if not roles:
        raise ValueError("an assistant entry needs the roles a caller must hold")
    return {
        "id": f"assist:{assistant}",
        "kind": "agent",
        "system": "assist",
        "title": display,
        "coverage": ", ".join(topics),
        "roles": sorted(roles),
        "access": [{"via": "a2a", "target": endpoint, "skills": topics}],
    }


def visible_to(entries: list[dict[str, Any]], caller_roles: frozenset[str]) -> list[str]:
    """Which entries a caller finds (as the map's role trimming does)."""
    return [e["id"] for e in entries if set(e["roles"]) <= caller_roles]
