"""The count of test messages on assist-db (F-ASS-15, MF-12).

At most 3 per person within 10 minutes, kept in assist-db: a new process of
assist-api on the same database counts on; two calls at once never both
pass the limit. Each run creates a fresh database on the development server
and drops it.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from guarantee.test_db_live import HOST, PORT, _as, run

from app.core.channel_test import LIMIT, mark
from app.db.channel_tests import DbChannelTests

pytestmark = pytest.mark.live

ANNA = "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"
BEN = "0b9d6c1e-52aa-4c59-8f0e-2f6a9d3c1e77"
NOW = datetime(2026, 11, 20, 21, 0, tzinfo=UTC)


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


@pytest.mark.req("FA-63", "AR-10")
def test_the_count_survives_a_new_process_and_slides_after_ten_minutes() -> None:
    async def body(db: str) -> None:
        first = DbChannelTests(_dsn(db, "assist_api"))
        for minute in range(LIMIT):
            assert await first.take(ANNA, NOW + timedelta(minutes=minute)) is None
        # A restart of assist-api: a new store on the same database.
        again = DbChannelTests(_dsn(db, "assist_api"))
        assert await again.take(ANNA, NOW + timedelta(minutes=9)) == 60  # noqa: PLR2004
        assert await again.take(BEN, NOW + timedelta(minutes=9)) is None
        assert await again.take(ANNA, NOW + timedelta(minutes=10)) is None
        api = await _as(db, "assist_api")
        try:
            rows = await api.fetch("SELECT mark, at FROM assist.channel_tests ORDER BY at")
        finally:
            await api.close()
        # The refused call left no row; the row of minute 0 is gone at minute 10.
        assert [r["mark"] for r in rows] == [mark(ANNA), mark(ANNA), mark(BEN), mark(ANNA)]
        assert ANNA not in repr(rows) and BEN not in repr(rows)

    run(body)


@pytest.mark.req("FA-63")
def test_calls_at_the_same_time_never_pass_the_limit_together() -> None:
    async def body(db: str) -> None:
        store = DbChannelTests(_dsn(db, "assist_api"))
        results = await asyncio.gather(*(store.take(ANNA, NOW) for _ in range(8)))
        assert sum(r is None for r in results) == LIMIT

    run(body)


@pytest.mark.req("AR-10")
def test_no_other_service_sees_the_count() -> None:
    async def body(db: str) -> None:
        await DbChannelTests(_dsn(db, "assist_api")).take(ANNA, NOW)
        for role in ("assist_core", "assist_gate", "assist_timer", "assist_reader"):
            con = await _as(db, role)
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await con.fetch("SELECT * FROM assist.channel_tests")
            finally:
                await con.close()

    run(body)
