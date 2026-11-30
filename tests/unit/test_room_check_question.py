"""One question, one correlation id, one audit row, one notice (ASS-22-A11, ASS-22-A13).

assist-core makes the correlation id of a question once, when the turn
starts, and hands it with the room to every call of the gate in that turn,
never a new one per call. After the turn it writes one `papaia.audit/1` row
per group-room question whose reads ran the rights check, and when the gate
fell back under the limit, the room gets the fixed notice of the code
catalogue in the room's language.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from papaia_kit.audit import validate_event
from papaia_kit.correlation import is_valid_correlation_id
from standins.routes import Routes

from app.auth.audit import AuditLog
from app.channels.codec import decode_event
from app.core.content import DataClass
from app.core.platform_tools import PlatformTool, RoomContext, ToolError
from app.core.room_checks import LIMIT_CODE, Question, room_key
from app.core.turn import PlannerStep, Proposal
from app.errors import CATALOG, message
from app.services.core_worker import AssistantConfig, Runtime
from app.services.main import CORE_WRITER

from .test_core_worker import ANNA, BEN, BOT, Workspace, ev

TOOL = PlatformTool(
    server="docs",
    tool="search_documents",
    description="Search the archive.",
    schema={"type": "object", "additionalProperties": False, "properties": {}},
    pin="sha256:p1",
    data_class=DataClass.INTERNAL,
)


class Remote:
    """The gate as the core sees it: records the room and the question of every call."""

    def __init__(self, *, limited: bool = False) -> None:
        self.limited = limited
        self.seen: list[tuple[RoomContext | None, Question | None]] = []

    async def offered(self) -> list[PlatformTool]:
        return [TOOL]

    async def call(
        self,
        tool: PlatformTool,
        args: dict[str, Any],
        room: RoomContext | None = None,
        *,
        question: Question | None = None,
    ) -> Mapping[str, Any]:
        self.seen.append((room, question))
        out: dict[str, Any] = {"text": "Vertrag: 3 Monate.", "data_class": "internal"}
        if room is not None and room.kind == "group":
            calls = 0 if self.limited else len(room.others)
            out |= {"withheld": self.limited, "checks": {"calls": calls, "limited": self.limited}}
        return out

    async def prepare(self, tool: PlatformTool, args: dict[str, Any]) -> Mapping[str, Any]:
        raise ToolError("ASSIST-TOOLS-UNKNOWN")

    async def confirm(self, card: str) -> Mapping[str, Any]:
        raise ToolError("ASSIST-TOOLS-CARD")


class TwoReads:
    """Two reads in one question, then the answer."""

    async def plan(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
        done = sum(1 for m in messages if m["role"] == "tool")
        if done < 2:  # noqa: PLR2004 - two reads
            return PlannerStep(None, (Proposal("docs__search_documents", {}),))
        return PlannerStep("Drei Monate.", ())


class Facts:
    async def read_text(self, task: str, text: str) -> dict[str, Any]:
        return {"facts": [text], "steers_assistant": False}


async def _active(action: str) -> frozenset[str]:
    return frozenset()


def runtime(remote: Remote) -> tuple[Runtime, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    cfg = AssistantConfig(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        own_id=BOT,
        roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"}), BEN: frozenset({"staff"})},
        tools=frozenset(),
        person="anna",
        persons={BEN: "ben"},
    )
    rt = Runtime(
        cfg,
        TwoReads(),
        Facts(),
        Workspace(),
        lambda k, f: None,
        stops=_active,
        routes=Routes(),
        platform=remote,
        audit=AuditLog(writer=CORE_WRITER, emit=rows.append),
    )
    return rt, rows


def in_group(rt: Runtime, mid: str) -> Any:
    raw = ev("Vera, Kündigungsfrist?", room="!g", mid=mid, members=(ANNA, BEN, BOT))
    return asyncio.run(rt.turn(*decode_event(raw)))


def checks_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r.get("operation") == "room_rights_check"]


@pytest.mark.req("AR-16", "SE-11")
def test_ass_22_a13_the_id_is_made_once_per_question_never_per_call() -> None:
    """ASS-22-A13: both reads of one question carry one id; the next question a new one."""
    remote = Remote()
    rt, _ = runtime(remote)
    in_group(rt, "$1")
    in_group(rt, "$2")
    (r1, q1), (r2, q2), (_, q3), (_, q4) = remote.seen
    assert r1 == r2 == RoomContext("group", ("ben",), 2)
    assert q1 is not None and q1 == q2 and q3 == q4 and q3 != q1
    assert is_valid_correlation_id(q1.correlation_id)
    assert q1.room == room_key("matrix", "!g")


@pytest.mark.req("AR-16", "SE-11")
def test_ass_22_a13_one_audit_row_per_room_question_with_its_id_and_counts() -> None:
    """ASS-22-A13: one row with the question's id, the room and the counts; no member."""
    remote = Remote()
    rt, rows = runtime(remote)
    in_group(rt, "$1")
    [row] = checks_rows(rows)
    [(_, question), _] = remote.seen
    assert question is not None
    assert row["correlation_id"] == question.correlation_id
    assert row["object_ref"] == {"type": "room", "id": question.room}
    assert row["detail"] == {"count": 1, "rows": 2}
    assert (row["sub"], row["result"]) == ("anna", "allowed")
    assert "ben" not in str(row) and "@ben" not in str(row)
    validate_event(row)


@pytest.mark.req("AR-16")
def test_a_direct_question_carries_its_id_and_writes_no_room_row() -> None:
    remote = Remote()
    rt, rows = runtime(remote)
    asyncio.run(rt.turn(*decode_event(ev("Kündigungsfrist?"))))
    (_, q1), (_, q2) = remote.seen
    assert q1 is not None and q1 == q2
    assert checks_rows(rows) == []


@pytest.mark.req("SE-11", "SE-12")
def test_ass_22_a11_the_room_gets_the_fixed_notice_when_the_limit_applied() -> None:
    """ASS-22-A11: the limit applied: the room hears the fixed notice in its language."""
    rt, rows = runtime(Remote(limited=True))
    out = in_group(rt, "$1")
    notice = message(LIMIT_CODE, "de")
    assert LIMIT_CODE in CATALOG and notice != CATALOG[LIMIT_CODE]
    assert [o.text for o in out.outgoing if o.room == "!g"].count(notice) == 1
    [row] = checks_rows(rows)
    assert (row["result"], row["error_code"], row["detail"]) == (
        "denied",
        LIMIT_CODE,
        {"count": 0, "rows": 0},
    )


@pytest.mark.req("SE-11")
def test_without_the_limit_the_room_gets_no_notice() -> None:
    rt, _ = runtime(Remote())
    out = in_group(rt, "$1")
    assert all(message(LIMIT_CODE, "de") != o.text for o in out.outgoing)
