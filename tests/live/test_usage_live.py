"""The usage counter in assist-db (F-ASS-31; ADR 0056).

Each service counts with its own role; a person counts once per row, the
digests of earlier days are gone, and the table holds no person.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid

import asyncpg
import pytest

from app.core.usage import CONVERSATIONS, TOOL_CALLS
from app.db.usage import DbUsage

pytestmark = pytest.mark.live

CORE = "postgresql://assist_core:dev-only-db@127.0.0.1:56432/assist"
GATE = "postgresql://assist_gate:dev-only-db@127.0.0.1:56432/assist"
API = "postgresql://assist_api:dev-only-db@127.0.0.1:56432/assist"


@pytest.mark.req("DS-06")
def test_each_service_counts_and_a_person_counts_once_per_row() -> None:
    # A day of its own far back, so earlier runs do not mix in.
    day = dt.date(2001, 1, 1) + dt.timedelta(days=uuid.uuid4().int % 3000)
    item = f"wiki-{uuid.uuid4().hex[:8]}/search_pages"
    person = f"person-{uuid.uuid4().hex}"

    async def go() -> list[tuple[str, str, int, int]]:
        for _ in range(3):
            await DbUsage(CORE).record(day, CONVERSATIONS, "", person)
        await DbUsage(GATE).record(day, TOOL_CALLS, item, person)
        await DbUsage(GATE).record(day, TOOL_CALLS, item, "someone-else")
        cells = await DbUsage(API).cells(day, day)
        con = await asyncpg.connect(API)
        try:
            dump = await con.fetch("SELECT * FROM assist.usage_daily WHERE day = $1", day)
            seen = await con.fetch("SELECT mark FROM assist.usage_seen")
        finally:
            await con.close()
        assert person not in repr(dump) and person not in repr(seen)
        return sorted((c.function, c.item, c.count, c.persons) for c in cells)

    assert asyncio.run(go()) == [
        (CONVERSATIONS, "", 3, 1),
        (TOOL_CALLS, item, 2, 2),
    ]
