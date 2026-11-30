"""Limit Flow's token exchange policy to Flow's own clients in the shared realm.

Flow's realm setup installs the client policy `flow-downscope` for every
token exchange of the realm: an exchanged token may not carry a scope its
subject token lacks. `assist-gate` exchanges the person's standing grant for
one audience and asks for that audience's scope, so the policy refuses it
(proposal docs/upstream/papaia-flow/0004). Until Flow limits the policy
itself, this adds the condition "client has the role flow-exchange" and gives
that role to Flow's clients.

Usage: scope_policy.py <client> [<client> ...]   (development realm only)
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

SETUP = Path(__file__).resolve().parents[3] / "docker" / "dev" / "keycloak" / "setup_realm.py"
POLICY, ROLE = "flow-downscope", "flow-exchange"


def _setup_module() -> Any:
    spec = importlib.util.spec_from_file_location("setup_realm", SETUP)
    assert spec and spec.loader  # noqa: S101 - a file of this repository
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def limit(admin: Any, realm: str, clients: list[str]) -> None:
    for client in clients:
        admin.post(f"/{realm}/clients/{admin.client_uuid(client)}/roles", {"name": ROLE})
    doc = admin.get(f"/{realm}/client-policies/policies")
    for policy in doc.get("policies", []):
        if policy["name"] != POLICY:
            continue
        kept = [c for c in policy["conditions"] if c["condition"] != "client-roles"]
        policy["conditions"] = [
            *kept,
            {"condition": "client-roles", "configuration": {"roles": [ROLE]}},
        ]
    admin.put(f"/{realm}/client-policies/policies", {"policies": doc.get("policies", [])})


def main() -> int:
    setup = _setup_module()
    env = setup.read_env()
    admin = setup.Admin("http://localhost:56080", env["ASSIST_DEV_KC_ADMIN_PASSWORD"])
    limit(admin, setup.REALM, sys.argv[1:])
    print(f"policy {POLICY}: only clients with the role {ROLE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
