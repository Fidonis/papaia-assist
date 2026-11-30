"""The emergency stop and the platform halt in the conversation step (ASS-34, PLT-61).

The core builds its stop check with `stop_check` (assist-db rows, the person
of the assistant and the platform's halt file); here the rows are a stand-in
and the halt file is real.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from papaia_kit.halt import HaltGuard

from app.core.stops import Check, Read, StopTarget, stop_check, wanted
from app.core.turn import PlannerStep, Proposal

from .test_turn import Planner, Workspace, ctx, event, mail, run
from .test_workflow_start import ORDER, Flows, Talk


def _halt(folder: Path, *, active: bool = True) -> None:
    doc = {"active": active, "since": 1_790_000_000, "reason": "drill", "by": "host:root"}
    (folder / ".t").write_text(json.dumps(doc), encoding="utf-8")
    (folder / ".t").replace(folder / "halt.json")


def _rows(rows: set[tuple[str, str]]) -> Read:
    async def read(t: StopTarget) -> frozenset[str]:
        return frozenset(s for s, v in rows if (s, v) in wanted(t))

    return read


async def _ask(check: Check, action: str = "chat.reply") -> frozenset[str]:
    return await check(action)


@pytest.mark.req("FA-73", "NF-06")
def test_under_the_platform_halt_the_turn_makes_no_model_call(tmp_path: Path) -> None:
    # ASS-34-A1 / PLT-61-A1: no new entry in the recording of the scripted model.
    _halt(tmp_path)
    check = stop_check(_rows(set()), HaltGuard(tmp_path), channel="web", assistant="vera")
    planner = Planner(PlannerStep("Antwort", ()))
    c = ctx(stopped=asyncio.run(_ask(check)), stop_check=check)
    r, reader, _, journal = run(event("Was steht an?"), c, planner)
    assert planner.seen == [] and reader.read == [] and r.outgoing == []
    assert ("turn.stopped", {}) in journal


@pytest.mark.req("FA-73", "NF-06")
def test_a_halt_set_while_the_turn_runs_holds_the_next_write(tmp_path: Path) -> None:
    check = stop_check(_rows(set()), HaltGuard(tmp_path), channel="web", assistant="vera")

    class Halting(Planner):
        async def plan(self, messages, tools):  # type: ignore[no-untyped-def]
            if len(self.seen) == 1:
                _halt(tmp_path)  # set between the read and the write
            return await super().plan(messages, tools)

    planner = Halting(
        PlannerStep(None, (Proposal("mail_unread", {}),)),
        PlannerStep(None, (Proposal("mail_mark_done", {"message_id": "m1"}),)),
        PlannerStep("Erledigt.", ()),
    )
    c = ctx(trust_level=3, levels={"mail.mark": 5}, stop_check=check)
    _, _, ws, journal = run(event("Markiere die Mail"), c, planner, Workspace([mail("m1", "x")]))
    assert ws.marked == []
    assert any(k == "turn.refused" and "STOP" in f["code"] for k, f in journal)


@pytest.mark.req("FA-73", "NF-06")
def test_a_card_confirmed_after_the_halt_runs_nothing(tmp_path: Path) -> None:
    # ASS-34-A5, PLT-61-A5: the stop is asked at the yes; nothing runs without it.
    flows = Flows(ORDER)
    t = Talk(flows)
    check = stop_check(_rows(set()), HaltGuard(tmp_path), channel="web", assistant="vera")
    t.c = replace(t.c, stop_check=check)
    t.say("Vera, neue Bestellung")
    t.say("Toner")
    t.say("2")
    _halt(tmp_path)
    assert "run-" not in t.say("ja")
    assert not flows.started


@pytest.mark.req("FA-73", "NF-06")
def test_the_stop_of_one_person_holds_only_her_assistant() -> None:
    # ASS-34-A4 in the core: each assistant asks with its own person.
    rows = {("person", "anna")}
    for person, held in (("anna", True), ("ben", False)):
        check = stop_check(_rows(rows), None, channel="web", assistant="fido", person=person)
        stopped = asyncio.run(_ask(check))
        planner = Planner(PlannerStep("Antwort", ()))
        r, *_ = run(event("Was steht an?"), ctx(stopped=stopped), planner)
        assert (planner.seen == []) is held and (r.outgoing == []) is held
