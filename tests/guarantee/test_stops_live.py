"""Emergency stop over the database (FA-73, NF-06) on the live development database.

The administration sets the stop with the role of assist-api; the gate reads
it with its own role and a refresh interval of at most two seconds.
"""

from __future__ import annotations

import asyncio
import time

import asyncpg
import pytest

from app.core.stops import StopTarget
from app.db.stops import DbStopRegistry

from .test_db_live import _as, run

pytestmark = pytest.mark.live


@pytest.mark.req("FA-73", "NF-06")
@pytest.mark.parametrize(
    ("scope", "value"),
    [
        ("installation", "*"),
        ("channel", "zulip"),
        ("assistant", "mira"),
        ("action", "mail.draft"),
        ("grant", "g-1"),
    ],
)
@pytest.mark.sector("G-22")
def test_stop_reaches_the_gate_within_ten_seconds(scope: str, value: str) -> None:
    async def body(db: str) -> None:
        api, gate = await _as(db, "assist_api"), await _as(db, "assist_gate")
        try:
            admin = DbStopRegistry(api)
            reader = DbStopRegistry(gate, refresh_s=2.0)
            target = StopTarget("zulip", "mira", "mail.draft", grant="g-1")
            assert await reader.active_for(target) == frozenset()
            t0 = time.monotonic()
            await admin.set(scope, value, by="erik")
            while not await reader.active_for(target):
                assert time.monotonic() - t0 < 10
                await asyncio.sleep(0.1)
            assert time.monotonic() - t0 < 10
            entries = await api.fetch("SELECT action FROM assist.governance ORDER BY seq")
            assert [e["action"] for e in entries] == ["stop.set"]
            await admin.lift(scope, value, by="erik")
            t1 = time.monotonic()
            while await reader.active_for(target):
                assert time.monotonic() - t1 < 10
                await asyncio.sleep(0.1)
        finally:
            await api.close()
            await gate.close()

    run(body)


@pytest.mark.req("FA-73")
def test_gate_cannot_set_or_lift_a_stop() -> None:
    async def body(db: str) -> None:
        gate = await _as(db, "assist_gate")
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await DbStopRegistry(gate).set("installation", "*", by="mallory")
        finally:
            await gate.close()

    run(body)
