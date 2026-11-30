"""Probe run inside a container of the installed assistant (tests/live/test_flow_relay_live.py).

Piped to `python -` of `assist-api` or `assist-core` by `docker exec`, so it
runs the image's own code with the container's environment: the gate's
address, the caller secret of that service and the platform PKI. It talks to
assist-gate only; the gate reaches Flow through the module relay with the
person's token exchanged for the audience `flow`. Prints one JSON line with
codes and ids, never a token.

Steps (`PROBE_STEP`):
- `present`: whether the service sees Flow installed (catalog entry `flow.runs`).
- `release`: as assist-api, the administration releases `PROBE_WORKFLOW`
  (`PROBE_ADMIN`) and lists what `PROBE_PERSON` may start.
- `start`: as assist-core, the offers of `PROBE_PERSON` and, when offered or
  with `PROBE_FORCE=1`, one start with `PROBE_INPUT` (JSON).
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from typing import Any

from app.core.turn_gate import SourceUnavailableError
from app.core.workflow_start import Draft, WorkflowError
from app.services import main
from app.services.gate_link import GateClient


async def release(env: dict[str, str]) -> dict[str, Any]:
    gate = GateClient(
        main.internal(env["ASSIST_GATE_URL"], 30),
        caller="assist-api",
        secret=env["ASSIST_GATE_API_SECRET"],
    )
    workflow = env["PROBE_WORKFLOW"]
    try:
        await gate.flow_release(env["PROBE_ADMIN"], workflow, on=True)
        listed = await gate.flow_list(env["PROBE_PERSON"])
    except WorkflowError as exc:
        return {"code": exc.code}
    return {"code": "", "listed": [w["workflow"] for w in listed if w.get("released")]}


async def start(env: dict[str, str]) -> dict[str, Any]:
    gate = main.person_gate(env)
    if gate is None:
        return {"code": "no-gate"}
    workflows, _ = gate.for_person(env["PROBE_PERSON"], env.get("ASSIST_ASSISTANT_ID", "fido"))
    if workflows is None:
        return {"code": "no-flow", "offered": []}
    try:
        offered = await workflows.offered()
    except SourceUnavailableError as exc:
        return {"code": exc.code, "offered": []}
    names = [o.workflow for o in offered]
    wanted = env["PROBE_WORKFLOW"]
    pin = next((o.pin for o in offered if o.workflow == wanted), "")
    if not pin and env.get("PROBE_FORCE") != "1":
        return {"code": "not-offered", "offered": names}
    draft = Draft(
        workflow=wanted,
        pin=pin or env.get("PROBE_PIN", "sha256:none"),
        key=f"assist-relay-live-{uuid.uuid4().hex}",
        values=json.loads(env.get("PROBE_INPUT", "{}")),
    )
    try:
        run = await workflows.start(draft)
    except WorkflowError as exc:
        return {"code": exc.code, "offered": names}
    return {"code": "", "offered": names, "run": run}


def main_probe() -> None:
    env = dict(os.environ)
    step = env.get("PROBE_STEP", "")
    service = "assist-api" if step == "release" else "assist-core"
    main._use_pki(service)  # noqa: SLF001 - the service's own TLS context
    env = dict(os.environ)
    if step == "present":
        out: dict[str, Any] = {"present": main.flow_start_enabled(env)}
    elif step == "release":
        out = asyncio.run(release(env))
    elif step == "start":
        out = asyncio.run(start(env))
    else:
        raise SystemExit("PROBE_STEP: present, release or start")
    print(json.dumps(out, sort_keys=True))


main_probe()
