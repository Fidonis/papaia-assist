"""The core renders assist-gate onto Flow's modules network and nothing else (ASS-31, ASS-39).

Rendered by a checkout of the core of contract generation 17 (`PAPAIA_CORE_ROOT`)
with Flow's add-on bundle (`PAPAIA_FLOW_ROOT`, the repository root of Flow):
the core checks the manifest, checks that Flow offers the network through its
entry `flow.runs`, and writes the overrides of the assistant. Nothing starts;
`make test-core-render` runs it. The core runs in its own locked environment.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.core

ROOT = Path(__file__).resolve().parents[2]
ASSIST = ROOT / "deploy" / "papaia-addon"
PROBE = Path(__file__).with_name("core_render_probe.py")
GATE = "assist-gate"


def _roots() -> tuple[Path, Path]:
    core, flow = os.environ.get("PAPAIA_CORE_ROOT", ""), os.environ.get("PAPAIA_FLOW_ROOT", "")
    if not core or not flow:
        pytest.fail("PAPAIA_CORE_ROOT and PAPAIA_FLOW_ROOT name the checkouts to render with")
    return Path(core).resolve(), Path(flow).resolve()


def render(tmp_path: Path, *, with_flow: bool) -> dict[str, Any]:
    core, flow = _roots()
    args = [str(PROBE), str(core), str(tmp_path / "config"), str(ASSIST)]
    if with_flow:
        args.append(str(flow / "deploy" / "papaia-addon"))
    # The core's environment, never this one: no variable of the assistant leaks in.
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "UV_CACHE_DIR")}
    done = subprocess.run(  # noqa: S603 - fixed arguments, paths of the checkouts
        [
            "uv",
            "run",
            "--locked",
            "--extra",
            "dev",
            "--project",
            str(core / "tools"),
            "python",
            *args,
        ],  # noqa: S607
        cwd=core / "tools",
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    result: dict[str, Any] = json.loads(done.stdout.strip().splitlines()[-1])
    return result


def _networks(overrides: dict[str, Any]) -> dict[str, set[str]]:
    """Networks each service of the assistant gains through the overrides."""
    out: dict[str, set[str]] = {}
    for doc in overrides.values():
        for name, service in ((doc or {}).get("services") or {}).items():
            out.setdefault(name, set()).update((service or {}).get("networks") or ())
    return out


@pytest.mark.req("AR-09", "OP-01", "OP-02")
def test_the_gate_alone_joins_the_modules_network_and_none_joins_flows_app_network(
    tmp_path: Path,
) -> None:
    result = render(tmp_path, with_flow=True)
    assert result["status"] in ("OK", "WARN"), result
    assert result["offer"] is None, result
    modules, flow_app = result["modules"], result["flow_app"]
    assert modules == "papaia-papaia-flow-modules"
    assert flow_app and flow_app != modules
    offers = {k: v for k, v in result["overrides"].items() if "-offer-" in k}
    assert list(offers) == ["docker-compose.papaia-assist-offer-papaia-flow.override.yml"]
    [offer] = offers.values()
    assert offer["networks"] == {modules: {"external": True}}
    gained = _networks(result["overrides"])
    # assist-gate keeps its own networks and gains exactly the modules network.
    own = yaml.safe_load((ASSIST / "docker-compose.yml").read_text(encoding="utf-8"))
    assert set(offer["services"]) == {GATE}
    assert set(offer["services"][GATE]["networks"]) == {*own["services"][GATE]["networks"], modules}
    for name, networks in gained.items():
        assert flow_app not in networks, name
        if name != GATE:
            assert modules not in networks, name
    # Nothing of the assistant is joined to Flow's app network in any file.
    assert flow_app not in json.dumps(result["overrides"])


@pytest.mark.req("AR-09", "SE-25", "OP-01")
def test_without_flow_the_assistant_installs_without_a_join(tmp_path: Path) -> None:
    result = render(tmp_path, with_flow=False)
    # ASS-31-A4: Flow is optional; the core lets the assistant install and start.
    assert result["status"] in ("OK", "WARN"), result
    assert result["required"] in (None, "OK", "WARN"), result
    assert result["offer"] is None
    assert not [k for k in result["overrides"] if "-offer-" in k or "-join" in k]
    assert result["modules"] not in json.dumps(result["overrides"])
