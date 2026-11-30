"""An installation without the assistant holds nothing of it (ASS-39-A3).

Rendered by a checkout of the core (`PAPAIA_CORE_ROOT`) with Flow's bundle
(`PAPAIA_FLOW_ROOT`), once with the assistant's bundle installed and once
without it (`tests/repo/core_render_probe.py --without`). Without it the
catalog, from which the navigation and the module switcher are drawn, names
no surface of the assistant, the realm sync plans no client of it, and no
override file of it is written; Flow is installed the same way in both. With
it, the same probe finds all of these: the check looks at the right places.
Nothing starts; `make test-core-render` runs it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from .test_flow_relay_render import ASSIST, PROBE, _roots

pytestmark = pytest.mark.core

MODULE = "papaia-assist"


def _probe(tmp_path: Path, *, with_assistant: bool) -> dict[str, Any]:
    import json  # noqa: PLC0415
    import os  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    core, flow = _roots()
    mode = [] if with_assistant else ["--without"]
    args = [str(PROBE), str(core), str(tmp_path / "config"), *mode, str(ASSIST)]
    args.append(str(flow / "deploy" / "papaia-addon"))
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


def _own_ids() -> set[str]:
    manifest = yaml.safe_load((ASSIST / "papaia-app.yaml").read_text(encoding="utf-8"))
    return {str(entry["id"]) for entry in manifest.get("exposes", [])}


@pytest.mark.req("OP-01", "AR-09")
def test_without_the_assistant_no_service_client_or_navigation_entry_of_it_exists(
    tmp_path: Path,
) -> None:
    own = _own_ids()
    assert own, "the bundle declares the assistant's surfaces"
    without = _probe(tmp_path / "without", with_assistant=False)
    assert MODULE not in without["providers"]
    assert not own & set(without["catalog_ids"])
    assert MODULE not in without["realm_modules"]
    assert not [name for name in without["files"] if "assist" in name]

    # The positive control: with the bundle, the same places name the assistant.
    installed = _probe(tmp_path / "with", with_assistant=True)
    assert MODULE in installed["providers"]
    assert own <= set(installed["catalog_ids"])
    assert MODULE in installed["realm_modules"]

    # Other modules are not touched: Flow is installed alike in both.
    flow_ids = set(without["catalog_ids"]) - own
    assert flow_ids and flow_ids <= set(installed["catalog_ids"])
    assert "papaia-flow" in without["realm_modules"] and "papaia-flow" in installed["realm_modules"]
