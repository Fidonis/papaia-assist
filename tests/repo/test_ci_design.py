"""The CI job `design`: pk-conform of the vendored kit, no repository secret (PLT-83)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _design_job() -> dict[str, Any]:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    job: dict[str, Any] = workflow["jobs"]["design"]
    return job


@pytest.mark.req("OP-10")
def test_the_design_job_needs_no_secret_and_no_other_repository() -> None:
    job = _design_job()
    text = json.dumps(job)
    for word in ("secrets.", "github.token", "GITHUB_TOKEN", "PAPAIA_KIT_READ_TOKEN"):
        assert word not in text, word
    for step in job["steps"]:
        given = step.get("with", {})
        assert "token" not in given
        assert "repository" not in given, "the job checks out no other repository"
        if "uses" in step:
            assert re.search(r"@[0-9a-f]{40}\b", step["uses"]), step["uses"]


@pytest.mark.req("OP-10")
def test_the_design_job_runs_the_vendored_kit_through_the_make_targets() -> None:
    runs = "\n".join(step.get("run", "") for step in _design_job()["steps"])
    assert "scripts/design-tools.sh" in runs
    assert "scripts/design-check.sh" in runs
    for script in ("design-tools.sh", "design-check.sh"):
        text = (SCRIPTS / script).read_text(encoding="utf-8")
        assert "git clone" not in text and "papaia-kit.git" not in text
    tools = (SCRIPTS / "design-tools.sh").read_text(encoding="utf-8")
    assert "vendor/papaia-kit/js/kit-js.lock" in tools
    assert "npm ci" in tools and "--ignore-scripts" in tools
    # Node refuses type stripping below node_modules: the package is unpacked to .pk/package.
    assert ".pk/package" in tools
    check = (SCRIPTS / "design-check.sh").read_text(encoding="utf-8")
    for flag in ("--design", "--themes light,dark", "--known ui/a11y-known.yaml", "--kit-dir"):
        assert flag in check, flag
    assert "scripts/check_design.py" in check and "ui/design-known.yaml" in check
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert re.search(r"^design: design-tools ", makefile, re.M)
    assert ".pk/" in (ROOT / ".gitignore").read_text(encoding="utf-8")


@pytest.mark.req("OP-10", "NF-11")
def test_the_design_job_runs_the_browser_journeys_of_the_chat_window() -> None:
    # ASS-42-A2, ASS-42-A5, ASS-44-A5, ASS-46-A1: one journey per criterion, in CI.
    runs = "\n".join(step.get("run", "") for step in _design_job()["steps"])
    assert "scripts/browser-check.sh" in runs
    check = (SCRIPTS / "browser-check.sh").read_text(encoding="utf-8")
    assert "tests/browser/journeys.mjs" in check and "tests/design_serve.py" in check
    assert "--deliver-on" in check and "--fresh-state" in check
    journeys = (ROOT / "tests" / "browser" / "journeys.mjs").read_text(encoding="utf-8")
    for journey in ('"phone"', '"keyboard"', '"first-use"', '"live"'):
        assert journey in journeys, journey
    assert "width: 390" in journeys
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert re.search(r"^browser: design-tools ", makefile, re.M)
