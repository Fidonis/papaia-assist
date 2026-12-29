"""assist-gate reaches the addresses papaia Flow declares (ASS-31, ASS-39; ADR 0065).

A stand-in tool server answers wherever the test puts it. In an installation the
address of a catalog entry works only when its service shares a network with
assist-gate and, at Flow's relay, when the relay forwards the path. This compares
Flow's real declarations with the assistant's package, without Docker.

`tests/golden/flow-addon/reach.json` holds what Flow declares: the entries the
assistant calls, the networks of its services that could answer and the routes of
its relay. `make test-core-render` compares it with the checkout of Flow in
`PAPAIA_FLOW_ROOT`; `ASSIST_UPDATE_GOLDEN=1` writes it from there.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "deploy" / "papaia-addon"
RECORDED = ROOT / "tests" / "golden" / "flow-addon" / "reach.json"
GATE = "assist-gate"
# The entries of Flow the assistant calls: its workflows and its tools.
ENTRIES = ("flow.runs", "flow.use")
SERVICES = ("flow-api", "flow-module-relay")
_DEFAULT = re.compile(r"\$\{\w+:-([^}]*)\}")


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path
    return data


def networks_of(compose: dict[str, Any], service: str) -> list[str]:
    """The names of the networks of `service` in Docker, with the default project."""
    names = compose["services"][service].get("networks") or []
    declared = compose["networks"]
    return sorted(
        _DEFAULT.sub(r"\1", str((declared[n] or {}).get("name") or f"<own>/{n}")) for n in names
    )


def declared_by_flow(flow: Path) -> dict[str, Any]:
    package = flow / "deploy" / "papaia-addon"
    entries = {e["id"]: e for e in _yaml(package / "papaia-app.yaml")["exposes"]}
    compose = _yaml(package / "docker-compose.yml")
    routes = _yaml(flow / "contract" / "relay-routes.yaml")["routes"]
    return {
        "addresses": {e: entries[e]["address"] for e in ENTRIES},
        "audiences": {e: entries[e]["audience"] for e in ENTRIES},
        "networks": {s: networks_of(compose, s) for s in SERVICES},
        "relay_routes": sorted({f"{r['method']} {r['path']}" for r in routes}),
    }


def gate_networks() -> set[str]:
    """What assist-gate is on: its own networks and those the core joins it to."""
    joined = {
        _DEFAULT.sub(r"\1", j["network"])
        for j in _yaml(PACKAGE / "papaia-app.yaml")["networks"]["join_addons"]
        if GATE in j["services"]
    }
    return {*networks_of(_yaml(PACKAGE / "docker-compose.yml"), GATE), *joined}


@pytest.fixture(scope="module")
def flow() -> dict[str, Any]:
    recorded: dict[str, Any] = json.loads(RECORDED.read_text(encoding="utf-8"))
    return recorded


@pytest.mark.req("AR-09", "AR-05", "OP-01")
@pytest.mark.parametrize("entry", ENTRIES)
def test_the_gate_shares_a_network_with_the_service_of_the_entry(
    flow: dict[str, Any], entry: str
) -> None:
    service = flow["addresses"][entry]["service"]
    assert gate_networks() & set(flow["networks"][service]), (entry, service)


@pytest.mark.req("AR-09", "OP-02")
def test_the_gate_does_not_reach_the_api_of_flow_itself(flow: dict[str, Any]) -> None:
    """An entry that names flow-api, as `flow.use` once did, is out of reach."""
    assert not gate_networks() & set(flow["networks"]["flow-api"])


@pytest.mark.req("AR-05")
def test_the_relay_forwards_the_path_of_the_tools(flow: dict[str, Any]) -> None:
    address = flow["addresses"]["flow.use"]
    if address["service"] == "flow-module-relay":
        assert f"POST {address['path']}" in flow["relay_routes"]


@pytest.mark.core
@pytest.mark.req("AR-09", "OP-01")
def test_the_recording_is_what_flow_declares(flow: dict[str, Any]) -> None:
    root = os.environ.get("PAPAIA_FLOW_ROOT", "")
    if not root:
        pytest.fail("PAPAIA_FLOW_ROOT names the checkout of papaia Flow to compare with")
    now = declared_by_flow(Path(root).resolve())
    if os.environ.get("ASSIST_UPDATE_GOLDEN"):
        RECORDED.write_bytes((json.dumps(now, indent=2, sort_keys=True) + "\n").encode())
        return
    assert flow == now
