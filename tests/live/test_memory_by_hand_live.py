"""An entry by hand in assist-db (ASS-47-A3, ME-48; FA-51, AR-10).

assist-api has no write right on the memory table; it stores an entry the
person writes herself through `assist.memory_note`, which sets owner, label,
purpose, state and the ceiling of the expiry itself. Each run creates a fresh
database on the development server and drops it.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import asyncpg
import pytest
from guarantee.test_db_live import _drop

from app.core.memory import PERSONAL, PURPOSE_ASSISTANCE
from app.db.shared import DbShared
from live.test_memory_model_live import AT, DAY, _dsn, _entry, _fresh_at

pytestmark = pytest.mark.live


@pytest.mark.req("FA-51", "AR-10")
def test_an_entry_by_hand_is_personal_confirmed_and_within_the_ceiling() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            api = DbShared(_dsn(db, "assist_api"), actor="assist-api")
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            asked = _entry("anna", "Kunde Z will vormittags angerufen werden.")
            # Whatever else the entry holds, only text, kind, room and expiry are taken.
            eid = await api.note(replace(asked, confirmed=False, expires_at=AT + 5000 * DAY))
            [(found_id, entry)] = await core.memory("anna")
            assert found_id == eid
            assert entry.content == "Kunde Z will vormittags angerufen werden."
            assert entry.label == PERSONAL and entry.purpose == PURPOSE_ASSISTANCE
            assert entry.confirmed and not entry.derived and entry.state == "aktiv"
            assert entry.origin_message == "form" and entry.source_refs == ()
            assert entry.expires_at is not None
            assert entry.expires_at <= entry.created_at + 1095 * DAY + 5
            assert await core.memory("ben") == []
            # The table itself stays closed to assist-api.
            con = await asyncpg.connect(_dsn(db, "assist_api"))
            try:
                async with con.transaction():
                    await con.execute("SELECT set_config('assist.principal', 'anna', true)")
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await con.execute(
                            "INSERT INTO assist.memory_entries (owner, content, kind,"
                            " origin_room, origin_msg, origin_at, label)"
                            " VALUES ('anna', 'x', 'fact', 'r', 'm', now(), 'oeffentlich')"
                        )
            finally:
                await con.close()
            # Without a person for the transaction nothing is written.
            con = await asyncpg.connect(_dsn(db, "assist_api"))
            try:
                with pytest.raises(asyncpg.RaiseError):
                    await con.fetchval("SELECT assist.memory_note('x', 'fact', 'web:anna', NULL)")
            finally:
                await con.close()
        finally:
            await _drop(db)

    asyncio.run(body())
