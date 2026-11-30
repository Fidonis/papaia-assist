"""`doctor` reports every network path that is not allowed (OP-02)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.cli import doctor
from app.ops.network import check_network

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "docker" / "assist" / "compose.yaml"


def profile() -> dict[str, Any]:
    return dict(yaml.safe_load(PROFILE.read_text()))


@pytest.mark.req("OP-02")
def test_shipped_profile_passes() -> None:
    assert check_network(profile()) == []
    assert doctor(["--network", str(PROFILE)]) == 0


@pytest.mark.req("OP-02")
@pytest.mark.parametrize(
    "change",
    [
        lambda c: c["networks"]["assist-reader"].pop("internal"),
        lambda c: c["services"]["assist-reader"]["networks"].append("assist-internal"),
        lambda c: c["services"]["assist-gate"]["networks"].append("default"),
        lambda c: c["services"]["assist-api"].update(ports=["8080:8080"]),
        lambda c: c["services"]["assist-core"].update(networks=["outside"]),
        # The reader's call network is assist-core's alone; the gate never joins it.
        lambda c: c["services"]["assist-gate"]["networks"].append("assist-reader-call"),
        lambda c: c["networks"]["assist-reader-call"].pop("internal"),
        # The core never joins the network of the model gateway and the reader.
        lambda c: c["services"]["assist-core"]["networks"].append("assist-reader"),
    ],
)
def test_every_other_path_is_reported(change: Any) -> None:
    c = copy.deepcopy(profile())
    change(c)
    assert check_network(c) != []


@pytest.mark.req("OP-02", "AR-04")
def test_the_reader_is_called_by_assist_core_on_a_network_of_their_own() -> None:
    c = profile()
    reader = c["services"]["assist-reader"]
    assert set(reader["networks"]) == {"assist-reader", "assist-reader-call"}
    members = {n for n, s in c["services"].items() if "assist-reader-call" in s["networks"]}
    assert members == {"assist-reader", "assist-core"}
    assert c["services"]["assist-core"]["environment"]["ASSIST_READER_URL"] == (
        "http://assist-reader:8080"
    )


@pytest.mark.req("OP-02")
def test_a_service_without_network_has_no_way_out() -> None:
    c = copy.deepcopy(profile())
    c["services"]["assist-key-init"] = {"image": "x", "network_mode": "none"}
    assert check_network(c) == []


@pytest.mark.req("OP-02")
@pytest.mark.parametrize("mode", ["host", "bridge", "service:litellm", "container:other"])
def test_a_network_mode_other_than_none_is_reported(mode: str) -> None:
    c = copy.deepcopy(profile())
    c["services"]["assist-key-init"] = {"image": "x", "network_mode": mode}
    assert check_network(c) == [f"assist-key-init: network_mode {mode} leads outside"]


@pytest.mark.req("OP-02")
def test_egress_only_through_flow_egress() -> None:
    c = copy.deepcopy(profile())
    c["services"]["assist-gate"]["networks"].append("flow-egress")
    assert check_network(c) == []


def _added_file(patch: Path, path: str) -> str:
    """Content of a file the patch creates (only `+` lines of its hunk)."""
    lines, inside = [], False
    for line in patch.read_text().splitlines():
        if line.startswith("+++ "):
            inside = line.split()[1] == f"b/{path}"
        elif inside and line.startswith("+"):
            lines.append(line[1:])
    return "\n".join(lines)


@pytest.mark.req("OP-02")
def test_proposed_core_profile_passes_the_network_check() -> None:
    patch = ROOT / "docs" / "upstream" / "papaia" / "0001-assist-profile.patch"
    compose = yaml.safe_load(_added_file(patch, "src/ai/assist/docker-compose.yml"))
    assert set(compose["services"]) == {
        "assist-api",
        "assist-core",
        "assist-gate",
        "assist-reader",
        "assist-db",
        "assist-migrate",
    }
    assert check_network(compose) == []
    assert compose["services"]["assist-reader"]["env_file"] == []
    assert all("assist" in s.get("profiles", []) for s in compose["services"].values())
