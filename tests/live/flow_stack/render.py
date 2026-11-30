"""Render a copy of papaia Flow's development stack that trusts the realm of this module.

Flow's own compose file is read and never changed. The copy differs in:

- its own project name, image tag and published ports, so a running
  development stack of Flow is left alone;
- no identity provider of its own: issuer, key set, token endpoint and
  administration base name the realm `papaia` of this module's Keycloak,
  which is attached to the stack's networks under the name `keycloak`;
- roles read from the claim this realm puts them in.

Usage: render.py <flow repository> <output file> <person id of the first administrator>
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

PROJECT = "papaia-assist-flow"
IMAGE = "papaia-flow:assist-live"
API_PORT = 56843
REALM = "papaia"
ISSUER = "http://localhost:56080"
# Created before the stack starts; this module's Keycloak joins them.
SHARED_NETWORKS = {"default": f"{PROJECT}-front", "flow-idp": f"{PROJECT}-idp"}
DROPPED = ("keycloak", "keycloak-db")
FLOW_NET, OWN_NET = "10.231.", "10.232."
SUBNET = "10.214.{}.0/27"


def _text(value: str) -> str:
    return value.replace("realms/flow-dev", f"realms/{REALM}").replace(
        "http://localhost:58080", ISSUER
    )


def _service(svc: dict[str, Any], dev_dir: Path, admin: str) -> None:
    if svc.get("image") == "papaia-flow:dev":
        svc["image"] = IMAGE
    if isinstance(svc.get("build"), dict):
        svc["build"]["context"] = str((dev_dir / svc["build"]["context"]).resolve())
    needs = svc.get("depends_on")
    if isinstance(needs, dict):
        for name in DROPPED:
            needs.pop(name, None)
    env = svc.get("environment")
    if isinstance(env, dict):
        for key, value in env.items():
            if isinstance(value, str):
                env[key] = _text(value)
        if "FLOW_OIDC_ISSUER" in env:
            env["FLOW_OIDC_ROLES_CLAIM"] = "roles"
        if "FLOW_BOOTSTRAP_ADMIN" in env:
            env["FLOW_BOOTSTRAP_ADMIN"] = admin
    for volume in svc.get("volumes", []):
        if isinstance(volume, dict) and volume.get("type") == "bind":
            volume["source"] = str((dev_dir / volume["source"]).resolve())


def render(flow_repo: Path, admin: str) -> dict[str, Any]:
    dev_dir = flow_repo / "deploy" / "compose" / "dev"
    source = (dev_dir / "docker-compose.yml").read_text("utf-8")
    # Flow's fixed addresses, moved so both stacks can run side by side.
    doc: dict[str, Any] = yaml.safe_load(source.replace(FLOW_NET, OWN_NET))
    doc["name"] = PROJECT
    for name in DROPPED:
        doc["services"].pop(name)
    for svc in doc["services"].values():
        _service(svc, dev_dir, admin)
    doc["services"]["flow-api"]["ports"] = [f"127.0.0.1:{API_PORT}:8444"]
    doc["services"]["flow-db"].pop("ports", None)
    # Own small subnets: a second stack of this size exhausts Docker's address pools.
    for n, (key, net) in enumerate(sorted(doc["networks"].items())):
        if not (net or {}).get("ipam"):
            doc["networks"][key] = {
                **(net or {}),
                "ipam": {"config": [{"subnet": SUBNET.format(n)}]},
            }
    for key, name in SHARED_NETWORKS.items():
        doc["networks"][key] = {"external": True, "name": name}
    return doc


def main() -> int:
    flow_repo, out, admin = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    out.write_text(yaml.safe_dump(render(flow_repo, admin), sort_keys=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
