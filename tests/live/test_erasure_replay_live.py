"""`erasure-replay` and `post-restore` on assist-db (ASS-19-A2, A3, A4; ADR 0048).

Each run creates a fresh database on the development server and drops it. The
restored state is the database as it is; the journal holds what happened after
the backup.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from api.test_backup_restore import journal_env
from guarantee.test_db_live import HOST, OWNER, PORT, run
from papaia_kit.erasure import ReplayTrigger

from app.auth.audit import AuditLog
from app.core.memory import PERSONAL, MemoryEntry
from app.core.reminders import Due
from app.db.erasure import DbRestored, DbSeq
from app.db.reminders import DbReminders
from app.db.shared import DbShared
from app.ops.erasure import eraser_from_env, erasure_replay, post_restore

pytestmark = pytest.mark.live

NOW = datetime.now(UTC).replace(microsecond=0)


def _dsn(db: str, role: str, password: str = "dev-only-db") -> str:
    return f"postgresql://{role}:{password}@{HOST}:{PORT}/{db}"


def _owner(db: str) -> str:
    return _dsn(db, OWNER[0], OWNER[1])


def _entry(content: str) -> MemoryEntry:
    at = int(NOW.timestamp())
    return MemoryEntry(
        owner="anna",
        content=content,
        kind="fact",
        origin_room="dm",
        origin_message="m",
        origin_at=at,
        label=PERSONAL,
        confirmed=True,
        derived=False,
        created_at=at,
        expires_at=at + 86400 * 30,
    )


async def _forced(db: str) -> set[str]:
    con = await asyncpg.connect(_owner(db))
    try:
        rows = await con.fetch(
            "SELECT relname FROM pg_class WHERE relforcerowsecurity AND relname = ANY($1::text[])",
            ["memory_entries", "reminders"],
        )
    finally:
        await con.close()
    return {r["relname"] for r in rows}


def test_replay_deletes_the_entry_and_keeps_the_delivery(tmp_path: Path) -> None:
    async def body(db: str) -> None:
        rows: list[dict[str, Any]] = []
        eraser = eraser_from_env(journal_env(tmp_path), audit=AuditLog(emit=rows.append))
        assert eraser is not None
        core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
        e1, e2 = await core.remember(_entry("E1")), await core.remember(_entry("E2"))
        api = DbReminders(_dsn(db, "assist_api"))
        r2 = await api.create("anna", "R2", NOW + timedelta(minutes=1), "UTC", max_active=9)
        # After the backup: E1 deleted, R2 delivered.
        eraser.memory("anna", e1, reason="user_request")
        eraser.delivered(Due(r2.id, "anna", r2.text, r2.due_at, r2.tz, False))
        result = await erasure_replay(
            eraser, DbRestored(_owner(db)).target(), trigger=ReplayTrigger.RESTORE, now=NOW
        )
        assert result.by_kind == {"erase": 1, "delivery": 1}
        kept = dict(await core.memory("anna"))
        assert e1 not in kept
        assert e2 in kept
        back = await api.get("anna", r2.id)
        assert back is not None
        assert back.state == "zugestellt"
        assert await DbSeq(_owner(db)).get() == result.last_seq
        assert await _forced(db) == {"memory_entries", "reminders"}

    run(body)


def test_post_restore_holds_occasions_on_the_database() -> None:
    async def body(db: str) -> None:
        api = DbReminders(_dsn(db, "assist_api"))
        r = await api.create("anna", "Anlass", NOW + timedelta(days=1), "UTC", max_active=9)
        con = await asyncpg.connect(_owner(db))
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', 'anna', true)")
                await con.execute(
                    "UPDATE assist.reminders SET trigger = 'anlass' WHERE id = $1::uuid", r.id
                )
        finally:
            await con.close()
        assert await post_restore(DbRestored(_owner(db)), now=NOW) == {
            "reminders_held": 1,
            "reminders_caught_up": 0,
        }
        held = await api.get("anna", r.id)
        assert held is not None
        assert held.state == "angehalten"
        assert await _forced(db) == {"memory_entries", "reminders"}

    run(body)


def test_post_restore_marks_overdue_jobs_and_the_delivery_is_caught_up() -> None:
    # ASS-19-A3 without the journal line: one more delivery, marked "nachgeholt".
    async def body(db: str) -> None:
        api = DbReminders(_dsn(db, "assist_api"))
        due_at = NOW - timedelta(minutes=20)
        r2 = await api.create("anna", "R2", due_at, "UTC", max_active=9)
        later = await api.create("anna", "R3", NOW + timedelta(hours=1), "UTC", max_active=9)
        counts = await post_restore(DbRestored(_owner(db)), now=NOW)
        assert counts == {"reminders_held": 0, "reminders_caught_up": 1}
        jobs = await _jobs(db)
        (job,) = [j for j, rid in jobs if rid == r2.id]
        due = await api.due(job, NOW)
        assert isinstance(due, Due)
        assert due.caught_up is True
        await api.delivered(due, channel="chat", now=NOW)
        back = await api.get("anna", r2.id)
        assert back is not None
        assert back.state == "zugestellt" and back.caught_up is True
        # Delivered once: the job settles on a second try.
        assert await api.due(job, NOW + timedelta(minutes=1)) == "settled"
        (other,) = [j for j, rid in jobs if rid == later.id]
        planned = await api.due(other, NOW + timedelta(hours=1))
        assert isinstance(planned, Due)
        assert planned.caught_up is False
        # The due service still sees id, kind and due time only.
        assert await _timer_columns(db) == {"job_id", "kind", "due_at", "fired_at"}

    run(body)


def test_a_new_grant_releases_the_held_occasions_on_the_database() -> None:
    async def body(db: str) -> None:
        api = DbReminders(_dsn(db, "assist_api"))
        occasion = {
            "integration": "mcp-paperless",
            "operation": "search_documents",
            "condition": {"correspondent_id": 17, "document_type_id": None, "tag_id": None},
            "mode": "einmalig",
            "watermark": "2026-11-20T08:00:00Z",
        }
        mine = await api.create_occasion("anna", "A", occasion, "UTC", check_at=NOW)
        ben = await api.create_occasion("ben", "B", occasion, "UTC", check_at=NOW)
        await post_restore(DbRestored(_owner(db)), now=NOW)
        check_at = NOW + timedelta(minutes=5)
        assert await api.release_occasions("anna", now=NOW, check_at=check_at) == 1
        back = await api.get("anna", mine.id)
        assert back is not None
        assert back.state == "geplant" and back.due_at == check_at
        still = await api.get("ben", ben.id)
        assert still is not None and still.state == "angehalten"
        jobs = await _jobs(db)
        assert [rid for _, rid in jobs].count(mine.id) == 1
        assert ben.id not in [rid for _, rid in jobs]
        assert await api.release_occasions("anna", now=NOW, check_at=check_at) == 0

    run(body)


async def _jobs(db: str) -> list[tuple[str, str]]:
    con = await asyncpg.connect(_owner(db))
    try:
        rows = await con.fetch(
            "SELECT job_id, reminder_id FROM assist.timer_jobs WHERE fired_at IS NULL"
            " AND reminder_id IS NOT NULL ORDER BY due_at"
        )
    finally:
        await con.close()
    return [(r["job_id"].hex, r["reminder_id"].hex) for r in rows]


async def _timer_columns(db: str) -> set[str]:
    con = await asyncpg.connect(_owner(db))
    try:
        rows = await con.fetch(
            "SELECT column_name FROM information_schema.column_privileges"
            " WHERE grantee = 'assist_timer' AND table_schema = 'assist'"
            " AND table_name = 'timer_jobs' AND privilege_type = 'SELECT'"
        )
    finally:
        await con.close()
    return {r["column_name"] for r in rows}
