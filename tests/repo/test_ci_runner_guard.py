"""Workflow lint: hosted runners for every job, the round trip on releases.

Every job runs on a runner hosted by GitHub (`ubuntu-latest`), a fresh machine
per job. A job that a pull request can start sees no secret, writes nothing and
keeps no credentials, and no workflow runs the code of a pull request with the
rights of the base repository. The install, backup and restore round trip
(ASS-41) is a named job of the live workflow on every release branch, so it can
be a required check.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
LIVE = WORKFLOWS / "live.yml"
IMAGES = WORKFLOWS / "images.yml"

# The one runner of every job.
RUNNER = "ubuntu-latest"
# Conditions that no pull request event can meet: a tag ref, a hand start.
NOT_A_PULL_REQUEST = (
    "startsWith(github.ref, 'refs/tags/v')",
    "github.event_name == 'workflow_dispatch'",
    # The weekly tag check of images.yml (docs/images.md, rule R1).
    "github.event_name == 'schedule' && github.event.schedule == '43 4 * * 1'",
)
# Triggers that run code of a pull request with the rights of the base repository.
FORBIDDEN_TRIGGERS = {"pull_request_target", "workflow_run"}


def _workflows() -> list[Path]:
    paths = sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))
    assert paths
    return paths


def _load(path: Path) -> dict[Any, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path.name
    return data


def _triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    # YAML 1.1 reads the key `on` as the boolean true.
    raw = workflow.get("on", workflow.get(True))
    if isinstance(raw, str):
        return {raw: None}
    if isinstance(raw, list):
        return dict.fromkeys(raw)
    assert isinstance(raw, dict)
    return raw


def _collapse(value: object) -> str:
    return re.sub(r"\s+", " ", str(value)).strip()


def _pull_request_jobs() -> list[tuple[str, str, dict[str, Any]]]:
    """Every job a pull request event can start, as (workflow, job id, job)."""
    found = []
    for path in _workflows():
        workflow = _load(path)
        if "pull_request" not in _triggers(workflow):
            continue
        for name, job in workflow["jobs"].items():
            condition = _collapse(job.get("if", ""))
            if any(condition == c for c in NOT_A_PULL_REQUEST):
                continue
            found.append((path.name, name, job))
    return found


def _run_lines(job: dict[str, Any]) -> str:
    return "\n".join(str(step.get("run", "")) for step in job.get("steps", []))


@pytest.mark.req("OP-10")
def test_no_workflow_runs_pull_request_code_with_base_rights() -> None:
    for path in _workflows():
        assert not FORBIDDEN_TRIGGERS & set(_triggers(_load(path))), path.name


@pytest.mark.req("OP-10")
def test_pull_request_jobs_exist_in_every_workflow_that_takes_pull_requests() -> None:
    names = {(w, j) for w, j, _ in _pull_request_jobs()}
    for job in ("lint", "test", "design", "commits", "secrets", "shellcheck", "hadolint"):
        assert ("ci.yml", job) in names, job
    assert ("images.yml", "images") in names
    assert ("live.yml", "roundtrip") in names
    assert ("images.yml", "release") not in names, "the release job runs on a version tag only"


@pytest.mark.req("OP-10")
def test_every_job_runs_on_a_hosted_runner() -> None:
    for path in _workflows():
        for name, job in _load(path)["jobs"].items():
            assert job["runs-on"] == RUNNER, f"{path.name}:{name}"


@pytest.mark.req("OP-10")
def test_pull_request_jobs_use_no_protected_environment_and_no_branch_name() -> None:
    for workflow, name, job in _pull_request_jobs():
        text = yaml.safe_dump(job)
        assert "environment" not in job, f"{workflow}:{name}: no protected environment on a PR job"
        assert "pull_request.head.ref" not in text, f"{workflow}:{name}: no branch name in a run"


@pytest.mark.req("OP-10")
def test_pull_request_jobs_see_no_secret_and_write_nothing() -> None:
    for workflow, name, job in _pull_request_jobs():
        text = yaml.safe_dump(job)
        assert "secrets." not in text, f"{workflow}:{name}"
        permissions = job.get("permissions", {"contents": "read"})
        assert set(permissions.values()) <= {"read", "none"}, f"{workflow}:{name}"
    for path in _workflows():
        assert _load(path).get("permissions") == {"contents": "read"}, path.name


@pytest.mark.req("OP-10")
def test_checkouts_of_pull_request_jobs_keep_no_credentials() -> None:
    for workflow, name, job in _pull_request_jobs():
        for step in job.get("steps", []):
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False, f"{workflow}:{name}"


@pytest.mark.req("OP-10")
def test_image_builds_install_the_second_platform_themselves() -> None:
    # A hosted runner is a fresh amd64 machine: every job that builds both
    # platforms installs the emulation from a pinned image before its builder.
    workflow = _load(IMAGES)
    assert re.search(
        r"tonistiigi/binfmt:[\w.-]+@sha256:[0-9a-f]{64}$", workflow["env"]["BINFMT_IMAGE"]
    )
    for name in ("images", "release"):
        steps = workflow["jobs"][name]["steps"]
        runs = [str(s.get("run", "")) for s in steps]
        emulation = [i for i, r in enumerate(runs) if "BINFMT_IMAGE" in r]
        builder = [i for i, r in enumerate(runs) if "docker buildx create" in r]
        assert len(emulation) == 1 and len(builder) == 1, name
        assert emulation[0] < builder[0], name
        assert "if" not in steps[emulation[0]], name


@pytest.mark.req("OP-05", "OP-06")
def test_live_workflow_runs_the_round_trip_on_every_release_branch() -> None:
    live = _load(LIVE)
    triggers = _triggers(live)
    assert triggers["push"] == {"branches": ["main", "releases/**"]}
    assert triggers["pull_request"] == {"branches": ["main", "releases/**"]}
    assert "merge_group" in triggers
    assert "workflow_dispatch" in triggers
    job = live["jobs"]["roundtrip"]
    assert job["name"] == "Install, backup and restore round trip (ASS-41)"
    assert "if" not in job, "a required check must run on every event of the workflow"
    assert job["timeout-minutes"] <= 30
    assert "make test-roundtrip" in _run_lines(job)


@pytest.mark.req("OP-10")
def test_the_full_live_suite_stays_a_hand_start() -> None:
    job = _load(LIVE)["jobs"]["live"]
    assert _collapse(job["if"]) == "github.event_name == 'workflow_dispatch'"
    run = _run_lines(job)
    for command in ("make dev-up", "make test-live", "make dev-reset"):
        assert command in run, command
