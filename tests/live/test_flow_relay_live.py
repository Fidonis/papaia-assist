"""An installed assistant starts a workflow of Flow through Flow's module relay (ASS-31, ASS-39).

Needs a core of contract generation 17 with Flow and the assistant installed
and started by `papaia-ctl` (`ASSIST_LIVE_PROJECT`, the compose project of the
assistant), a workflow released in Flow for the conversation and startable by
`ASSIST_LIVE_PERSON` but not by `ASSIST_LIVE_OTHER` (person ids), an
administrator of the assistant `ASSIST_LIVE_ADMIN`, the grants of both persons
given on the assistant's delegation page, and the workflow's input as JSON in
`ASSIST_LIVE_INPUT`. For the run without Flow, `ASSIST_LIVE_PROJECT_NO_FLOW`
names the assistant of an installation without Flow.

The probe (tests/live/relay_probe.py) runs inside the assistant's containers
with their own environment: the gate's address, the caller secret and the
platform PKI. The assistant's only way to Flow is assist-gate on Flow's modules
network; the address comes from the catalog entry `flow.runs`.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

pytestmark = [pytest.mark.live, pytest.mark.stack]

PROBE = Path(__file__).with_name("relay_probe.py")


def _need(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        pytest.fail(f"{name} must be set (see the module docstring)")
    return value


def probe(project: str, service: str, **values: str) -> dict[str, Any]:
    """Run the probe in `<project>-<service>-1`; the values go in as PROBE_* variables."""
    args = ["docker", "exec", "-i"]
    for key, value in values.items():
        args += ["-e", f"PROBE_{key.upper()}={value}"]
    args += [f"{project}-{service}-1", "python", "-"]
    done = subprocess.run(  # noqa: S603 - fixed arguments, the container of the installation
        args,
        input=PROBE.read_text(encoding="utf-8"),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    result: dict[str, Any] = json.loads(done.stdout.strip().splitlines()[-1])
    return result


@pytest.mark.req("AR-09", "SE-02", "FA-06")
def test_a_released_workflow_starts_through_the_relay_as_the_person() -> None:
    project, workflow = _need("ASSIST_LIVE_PROJECT"), _need("ASSIST_LIVE_WORKFLOW")
    person, other = _need("ASSIST_LIVE_PERSON"), _need("ASSIST_LIVE_OTHER")
    for service in ("assist-api", "assist-core"):
        assert probe(project, service, step="present") == {"present": True}, service
    released = probe(
        project,
        "assist-api",
        step="release",
        workflow=workflow,
        admin=_need("ASSIST_LIVE_ADMIN"),
        person=person,
    )
    assert released["code"] == "" and workflow in released["listed"], released
    # ASS-31-A1: offered to the person and started once, as the person.
    started = probe(
        project,
        "assist-core",
        step="start",
        workflow=workflow,
        person=person,
        input=_need("ASSIST_LIVE_INPUT"),
    )
    assert started["code"] == "" and started["run"], started
    # ASS-31-A2: not offered to the other person; a direct start ends with Flow's refusal.
    refused = probe(
        project,
        "assist-core",
        step="start",
        workflow=workflow,
        person=other,
        input=_need("ASSIST_LIVE_INPUT"),
        force="1",
    )
    assert workflow not in refused["offered"], refused
    assert refused["code"] in ("ASSIST-WORKFLOW-NOT-RELEASED", "ASSIST-WORKFLOW-CHANGED"), refused


@pytest.mark.req("AR-09", "SE-25")
def test_without_flow_the_assistant_runs_and_offers_no_workflow() -> None:
    project = _need("ASSIST_LIVE_PROJECT_NO_FLOW")
    # ASS-31-A4: installed and started; Flow is not seen, nothing is offered.
    for service in ("assist-api", "assist-core"):
        assert probe(project, service, step="present") == {"present": False}, service
    answer = probe(
        project,
        "assist-core",
        step="start",
        workflow="any",
        person="00000000-0000-4000-8000-000000000001",
    )
    assert answer == {"code": "no-flow", "offered": []}
