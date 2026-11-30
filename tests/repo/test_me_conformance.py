"""The kit's conformance programme me-v2 runs in CI against a test instance (ME-19-A3, FA-77).

`make conformance-me` (scripts/me_conformance.py) starts the kit's test issuer
and assist-api, as the image builds it from the environment, on the loopback
and runs `papaia-kit conformance me-v2` with the add-on's declaration against
`/api/v2/me`. The CI job `me-conformance` calls that target on every change.
The issuer signs any token, so it stays a test tool: pinned to the kit's
commit, outside every image.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET  # noqa: S405 - reads the report this test run wrote
from pathlib import Path
from typing import Any

import me_conformance as mc
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
TESTING = ROOT / "vendor" / "papaia-kit" / "testing"
CHECKS = [
    "declaration",
    "unauthorized",
    "read",
    "precondition",
    "stale",
    "idempotency",
    "field-errors",
    "fresh-login",
    "deletion-receipt",
]


def _ci() -> dict[Any, Any]:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.mark.req("FA-77", "OP-10")
def test_the_ci_runs_the_programme_against_the_test_instance_on_every_change() -> None:
    ci = _ci()
    # YAML 1.1 reads the key `on` as the boolean true.
    triggers = ci.get("on") or ci.get(True)
    assert isinstance(triggers, dict)
    assert {"push", "pull_request"} <= set(triggers)
    job = ci["jobs"]["me-conformance"]
    assert "if" not in job
    runs = [str(s.get("run", "")) for s in job["steps"]]
    assert "uv sync --locked" in runs
    assert any(r.startswith("make conformance-me REPORT=") for r in runs)
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "\t$(UV_RUN) python scripts/me_conformance.py" in makefile


@pytest.mark.req("FA-77")
def test_the_programme_is_the_kits_with_the_add_ons_declaration() -> None:
    source = (ROOT / "scripts" / "me_conformance.py").read_text(encoding="utf-8")
    assert (
        '"papaia_kit.cli",\n                    "conformance",\n                    "me-v2",'
        in source
    )
    assert mc.DECLARATION == ROOT / "deploy" / "papaia-addon" / "papaia-app.yaml"
    assert mc.AUDIENCE == "assist-api"
    # assist-api as the image starts it, not a stand-in of the tests.
    assert 'build("assist-api")' in mc.SERVE


@pytest.mark.req("OP-10")
def test_the_test_issuer_is_the_kits_file_of_the_locked_commit() -> None:
    lock = tomllib.loads((TESTING / "kit-testing.lock").read_text(encoding="utf-8"))
    kit = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))
    assert lock["version"] == kit["version"]
    assert lock["commit"] == kit["commit"]
    paths = {e["path"] for e in lock["files"]}
    assert paths == {"vendor/papaia-kit/testing/issuer.py", "vendor/papaia-kit/testing/LICENSE"}
    assert sorted(p.name for p in TESTING.iterdir()) == ["LICENSE", "issuer.py", "kit-testing.lock"]
    for entry in lock["files"]:
        assert hashlib.sha256((ROOT / entry["path"]).read_bytes()).hexdigest() == entry["sha256"]
    assert (TESTING / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")


@pytest.mark.req("OP-10")
def test_no_image_contains_the_test_issuer() -> None:
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert (
        ignore[[i for i, line in enumerate(ignore) if line and not line.startswith("#")][0]] == "**"
    )
    assert not [line for line in ignore if line.startswith("!") and "testing" in line]
    images = (ROOT / "docker" / "images.toml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "docker" / "assist" / "Dockerfile").read_text(encoding="utf-8")
    assert "testing" not in images and "issuer" not in dockerfile


@pytest.mark.req("OP-10")
def test_the_instance_listens_on_the_loopback_without_the_shells_settings() -> None:
    assert mc.HOST == "127.0.0.1"
    assert all("SECRET" not in k and "KEY" not in k and "TOKEN" not in k for k in mc.PASS_ENV)


@pytest.mark.req("FA-77", "FA-52")
def test_the_programme_passes_against_the_test_instance(tmp_path: Path) -> None:
    report = tmp_path / "me-v2.junit.xml"
    run = subprocess.run(  # noqa: S603 - the script of this repository, fixed arguments
        [sys.executable, str(ROOT / "scripts" / "me_conformance.py"), "--junit", str(report)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "conformance me-v2: 9 checks, 0 failed" in run.stdout + run.stderr
    suite = ET.parse(report).getroot()  # noqa: S314 - the report of this run
    cases = [c.get("name") for c in suite.iter("testcase")]
    assert cases == CHECKS
    assert suite.get("failures") == "0" and suite.get("errors") == "0"
    assert suite.get("skipped") == "0"
