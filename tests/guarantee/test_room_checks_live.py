"""The tally of rights checks per room and minute in assist-db (ASS-22-A11).

Two gates with their own connections share one count: the advisory lock per
room keeps two questions that arrive at once from both getting through. Only
assist-gate reads and writes the table. Runs on a fresh database of the
development server.
"""

from __future__ import annotations

import asyncio

import asyncpg
import pytest

from app.core.room_checks import WINDOW_S, RoomCheckLimit
from app.db.room_checks import DbRoomChecks

from .test_db_live import HOST, PORT, _as, run

pytestmark = pytest.mark.live

ROOM = "web:room:" + "e" * 32
OTHER = "web:room:" + "f" * 32


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


@pytest.mark.req("SE-11")
def test_ass_22_a11_two_gates_share_the_count_of_a_room_in_the_database() -> None:
    """ASS-22-A11: limit 10, two gates, eight questions of three checks at once: three pass."""

    async def body(db: str) -> None:
        now = [1_800_000_000.0]
        gates = [
            RoomCheckLimit(DbRoomChecks(_dsn(db, "assist_gate")), 10, clock=lambda: now[0])
            for _ in range(2)
        ]
        taken = await asyncio.gather(*(g.take(ROOM, 3) for g in gates * 4))
        assert taken.count(True) == 3
        assert await gates[0].take(ROOM, 1) is True
        assert await gates[1].take(ROOM, 1) is False
        # Another room counts on its own.
        assert await gates[1].take(OTHER, 10) is True
        # The minute slides: what is older than 60 s is gone from the count.
        now[0] += WINDOW_S + 1
        assert await gates[1].take(ROOM, 10) is True

    run(body)


@pytest.mark.req("SE-11")
def test_only_the_gate_may_touch_the_tally_and_it_holds_no_person() -> None:
    async def body(db: str) -> None:
        core = await _as(db, "assist_core")
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await core.fetch("SELECT * FROM assist.room_checks")
        finally:
            await core.close()
        gate = await _as(db, "assist_gate")
        try:
            cols = await gate.fetch(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_schema = 'assist' AND table_name = 'room_checks' ORDER BY 1"
            )
            assert [c["column_name"] for c in cols] == ["at", "calls", "room"]
            with pytest.raises(asyncpg.CheckViolationError):
                await gate.execute(
                    "INSERT INTO assist.room_checks (room, at, calls) VALUES ($1, 1, 0)", ROOM
                )
        finally:
            await gate.close()

    run(body)
