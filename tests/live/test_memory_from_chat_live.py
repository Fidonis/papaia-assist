"""Saving, changing and deleting from the chat with the role of assist-core (ADR 0042, ADR 0049).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import asyncio

import pytest
from guarantee.test_db_live import _drop

from app.core import memory_log
from app.core.content import DataClass
from app.core.memory import SourceRef
from app.db.shared import DbShared
from live.test_memory_model_live import _dsn, _entry, _fresh_at

pytestmark = pytest.mark.live


def _note(operation: str, entry: int | None = None) -> memory_log.Note:
    return memory_log.by_service(
        operation,
        person="anna",
        service="assist-core",
        correlation_id="0f0e0d0c-0b0a-4908-8706-050403020100",
        at=1_800_000_000.0,
        **({} if entry is None else {"entry": str(entry)}),
    )


@pytest.mark.req("FA-52", "AR-10")
def test_assist_core_changes_and_deletes_only_the_entries_of_its_person() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            api = DbShared(_dsn(db, "assist_api"), actor="assist-api")
            eid = await core.remember(_entry("anna", "MARKE-1"), _note(memory_log.CREATED))
            # Another person's entry, or a text that changed meanwhile: nothing happens.
            assert not await core.correct("ben", eid, "MARKE-1", "MARKE-B")
            assert not await core.correct("anna", eid, "MARKE-0", "MARKE-B")
            changed = _note(memory_log.CHANGED, eid)
            assert await core.correct("anna", eid, "MARKE-1", "MARKE-2", changed)
            assert [e.content for _, e in await core.memory("anna")] == ["MARKE-2"]
            with pytest.raises(KeyError):
                await core.forget("ben", eid)
            await core.forget("anna", eid, _note(memory_log.UNDONE, eid))
            assert await core.memory("anna") == []
            log = [line.operation for line in await api.memory_log("anna")]
            assert log == ["deleted", "changed", "created"]
        finally:
            await _drop(db)

    asyncio.run(body())


@pytest.mark.req("FA-50", "AR-10")
def test_assist_api_clears_the_source_references_of_one_conversation() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            api = DbShared(_dsn(db, "assist_api"), actor="assist-api")
            ref = SourceRef("docs", "page", "p-1", DataClass.INTERNAL)
            for person in ("anna", "ben"):
                await core.mark_sources(person, f"web:{person}", (ref,))
            await api.clear_sources("anna", "web:ben")
            await api.clear_sources("anna", "web:anna")
            assert await core.recent_sources("anna", "web:anna", turns=5) == []
            assert await core.recent_sources("ben", "web:ben", turns=5) == [ref]
        finally:
            await _drop(db)

    asyncio.run(body())
