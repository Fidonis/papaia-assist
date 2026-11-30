"""Where the usage figures come from: code at the end of a step (F-ASS-31; ADR 0056).

An answered step of the person counts as a conversation, a call of a released
tool counts for its catalog entry. Only day, function, entry and the counts
are kept; nothing the person said, asked or got back.
"""

from __future__ import annotations

import asyncio
import datetime as dt

import pytest
from standins.mcp import SEARCH
from standins.routes import Routes
from unit.test_core_worker import ANNA, BEN, BOT, Inbox, Planner, Reader, Sender, Workspace, ev
from unit.test_gate_tools import Rig, pin_of, run

from app.core.platform_tools import ALL
from app.core.shared import MemoryShared
from app.core.usage import CONVERSATIONS, TOOL_CALLS, MemoryUsage
from app.services.core_worker import AssistantConfig, Runtime, Worker


@pytest.mark.req("DS-06")
def test_a_tool_call_counts_for_its_catalog_entry_without_the_person() -> None:
    r = Rig()
    r.link.usage = counter = MemoryUsage()
    run(r.api.tool_release("erik", "wiki", "search_pages", scope=ALL, reads_only=True))
    r.wiki.answer = lambda sub, tool, args: "Seite Projekt Lindenhof"
    for person in ("anna", "ben", "anna"):
        run(
            r.core.tool_call(person, "wiki", "search_pages", pin_of(SEARCH), {"query": "Lindenhof"})
        )
    [cell] = counter.daily.values()
    day = dt.datetime.fromtimestamp(r.now, dt.UTC).date()
    assert (cell.day, cell.function, cell.item, cell.count, cell.persons) == (
        day,
        TOOL_CALLS,
        "wiki/search_pages",
        3,
        2,
    )
    assert "Lindenhof" not in repr(counter.daily) and "anna" not in repr(counter.daily)


def _worker(counter: MemoryUsage, now: float) -> tuple[Worker, Sender]:
    cfg = AssistantConfig(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        own_id=BOT,
        roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"})},
        person="anna",
    )

    async def active(action: str) -> frozenset[str]:
        return frozenset()

    runtime = Runtime(
        cfg,
        Planner(),
        Reader(),
        Workspace(),
        lambda k, f: None,
        stops=active,
        routes=Routes(),
        shared=MemoryShared(),
        clock=lambda: now,
        usage=counter,
    )
    sender = Sender()
    return Worker(Inbox(), runtime.turn, sender, lambda k, f: None), sender


@pytest.mark.req("DS-06")
def test_an_answered_step_of_the_person_counts_as_a_conversation() -> None:
    counter = MemoryUsage()
    now = 1_800_000_000.0
    w, sender = _worker(counter, now)

    async def go() -> None:
        for mid in ("$1", "$2"):
            await w.process(ev("Was steht heute an?", mid=mid))
        # Someone else in a group room is not the person of this assistant.
        await w.process(
            ev("Hallo", room="!grp", sender=BEN, mid="$3", members=(ANNA, BEN, BOT), dm=None)
        )

    asyncio.run(go())
    assert sender.sent
    [cell] = counter.daily.values()
    assert (cell.function, cell.item, cell.count, cell.persons) == (CONVERSATIONS, "", 2, 1)
    assert cell.day == dt.datetime.fromtimestamp(now, dt.UTC).date()
    assert "Teamrunde" not in repr(counter.daily)
