"""Deleting and correcting in assist-db from the personal area (ASS-08-A2 to A4; FA-52, AR-10).

Each run creates a fresh database on the development server and drops it. The
search for the marker reads every row of every table of the schema as the
owner, the way a database dump would.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from guarantee.test_db_live import PASSWORDS, _drop

from app.db.migrate import migrate
from app.db.reminders import DbReminders
from app.db.shared import DbShared
from live.test_memory_model_live import _dsn, _entry, _fresh_at, _owner

pytestmark = pytest.mark.live

MARK = "MARKE-G-L"


async def _dump(con: asyncpg.Connection) -> str:
    """Every row of every table of the schema as text, read past the row rules."""
    tables = await con.fetch(
        "SELECT c.relname, c.relforcerowsecurity FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'assist' AND c.relkind = 'r'"
    )
    out = []
    for t in tables:
        name, forced = t["relname"], t["relforcerowsecurity"]
        # Names come from the catalogue of this throwaway database, never from input.
        assert re.fullmatch(r"[a-z_]+", name), name
        if forced:
            await con.execute(f"ALTER TABLE assist.{name} NO FORCE ROW LEVEL SECURITY")
        rows = await con.fetch(f"SELECT row_to_json(x)::text AS r FROM assist.{name} x")  # noqa: S608
        if forced:
            await con.execute(f"ALTER TABLE assist.{name} FORCE ROW LEVEL SECURITY")
        out += [r["r"] for r in rows]
    return "\n".join(out)


@pytest.mark.req("FA-52", "AR-10")
def test_a_deleted_entry_leaves_its_marker_in_no_table() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            api = DbShared(_dsn(db, "assist_api"), actor="assist-api")
            gone = await core.remember(_entry("anna", f"Projekt {MARK} ist geheim."))
            kept = await core.remember(_entry("anna", "Kurze Antworten."))
            await core.remember(_entry("ben", "Bens Eintrag."))
            # Ben cannot delete or correct Anna's entry.
            with pytest.raises(KeyError):
                await api.forget("ben", gone)
            assert not await api.correct("ben", kept, "Kurze Antworten.", "von Ben")
            await api.forget("anna", gone)
            await api.journal("anna", "memory.deleted", {"entry": str(gone), "receipt": "r-1"})
            # A correction applies only to the content that was read (ASS-08-A2).
            assert await api.correct("anna", kept, "Kurze Antworten.", "Ausführliche Antworten.")
            assert not await api.correct("anna", kept, "Kurze Antworten.", "Gar keine.")
            mine = await core.memory("anna")
            assert [e.content for _, e in mine] == ["Ausführliche Antworten."]
            con = await _owner(db)
            try:
                dump = await _dump(con)
                deletions = await con.fetch(
                    "SELECT entry_id, owner, reason FROM assist.memory_deletions"
                )
            finally:
                await con.close()
            assert MARK not in dump
            assert [tuple(r) for r in deletions] == [(gone, "anna", "person")]
            assert json.dumps({"entry": str(gone), "receipt": "r-1"})[1:-1] in dump
            # Deleting everything leaves Ben's entry alone.
            assert await api.forget_all("anna") == 1
            assert await core.memory("anna") == []
            assert len(await core.memory("ben")) == 1
        finally:
            await _drop(db)

    asyncio.run(body())


@pytest.mark.req("FA-52")
def test_correcting_a_derived_entry_keeps_origin_label_and_expiry() -> None:
    """ASS-08-A2 and ADR 0043 point 5 in assist-db."""

    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            api = DbShared(_dsn(db, "assist_api"), actor="assist-api")
            learned = _entry("anna", "Termine lieber vormittags.", confirmed=False, derived=True)
            eid = await core.remember(learned)
            [(_, before)] = await core.memory("anna")
            assert await api.correct(
                "anna", eid, "Termine lieber vormittags.", "Termine lieber nachmittags."
            )
            [(_, after)] = await core.memory("anna")
            assert after == replace(before, content="Termine lieber nachmittags.", confirmed=True)
            assert after.derived is True
        finally:
            await _drop(db)

    asyncio.run(body())


@pytest.mark.req("FA-52")
def test_the_upgrade_removes_the_content_of_entries_only_marked_as_deleted() -> None:
    async def body() -> None:
        db = await _fresh_at(19)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            eid = await core.remember(_entry("anna", f"Alt {MARK}."))
            # The function of migration 0009 only set deleted_at.
            await core.forget("anna", eid)
            con = await _owner(db)
            try:
                assert MARK in await _dump(con)
                await migrate(con, PASSWORDS)
                assert MARK not in await _dump(con)
            finally:
                await con.close()
        finally:
            await _drop(db)

    asyncio.run(body())


@pytest.mark.req("FA-52")
def test_assist_api_deletes_only_the_persons_own_reminders() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            store = DbReminders(_dsn(db, "assist_api"))
            due = datetime.now(UTC) + timedelta(days=1)
            for owner in ("anna", "anna", "ben"):
                await store.create(owner, f"R {owner}", due, "UTC", max_active=5)
            assert await store.erase("anna") == 2
            assert await store.active("anna") == []
            assert len(await store.active("ben")) == 1
            con = await _owner(db)
            try:
                jobs = await con.fetchval("SELECT count(*) FROM assist.timer_jobs")
            finally:
                await con.close()
            assert jobs == 1
        finally:
            await _drop(db)

    asyncio.run(body())
