"""The restored assist-db for the module actions `erasure-replay` and `post-restore` (ADR 0048).

Both run in `assist-migrate` with the owner role, after the database is back
and before the services start. Memory and reminders are changed through the
same functions and row rules as by the services: each line is applied with
`assist.principal` set to its person. Only the list of persons, the hold of
reminders by occasion and the mark "caught up" on the jobs of reminders by
time need every row; for that one transaction lifts the forced row rule of the
two tables, as migration 0019 does, and sets it again before it commits.
"""

from __future__ import annotations

from datetime import datetime

import asyncpg

from app.core.reminders import DELIVERABLE, RUN_END
from app.db.reminders import DbReminders
from app.db.shared import DbShared
from app.ops.erasure import STATE_KEY, Restored


class DbSeq:
    """The applied position in `assist.erasure_state`."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def get(self) -> int:
        con = await asyncpg.connect(self.dsn)
        try:
            value = await con.fetchval(
                "SELECT applied_seq FROM assist.erasure_state WHERE module = $1", STATE_KEY
            )
        finally:
            await con.close()
        return int(value or 0)

    async def put(self, seq: int) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            await con.execute(
                "INSERT INTO assist.erasure_state (module, applied_seq) VALUES ($1, $2)"
                " ON CONFLICT (module) DO UPDATE SET applied_seq = EXCLUDED.applied_seq",
                STATE_KEY,
                seq,
            )
        finally:
            await con.close()


class _AllRows:
    """One transaction of the owner over every row of memory and reminders."""

    def __init__(self, con: asyncpg.Connection) -> None:
        self.con = con

    async def __aenter__(self) -> asyncpg.Connection:
        self.tx = self.con.transaction()
        await self.tx.start()
        await self.con.execute("ALTER TABLE assist.memory_entries NO FORCE ROW LEVEL SECURITY")
        await self.con.execute("ALTER TABLE assist.reminders NO FORCE ROW LEVEL SECURITY")
        await self.con.execute("ALTER TABLE assist.occasions NO FORCE ROW LEVEL SECURITY")
        return self.con

    async def __aexit__(self, kind: object, exc: object, tb: object) -> None:
        if exc is not None:
            await self.tx.rollback()
            return
        await self.con.execute("ALTER TABLE assist.memory_entries FORCE ROW LEVEL SECURITY")
        await self.con.execute("ALTER TABLE assist.reminders FORCE ROW LEVEL SECURITY")
        await self.con.execute("ALTER TABLE assist.occasions FORCE ROW LEVEL SECURITY")
        await self.tx.commit()


class DbRestored:
    """The owner's way into the restored database."""

    def __init__(self, owner_dsn: str) -> None:
        self.dsn = owner_dsn

    async def owners(self) -> frozenset[str]:
        con = await asyncpg.connect(self.dsn)
        try:
            async with _AllRows(con) as rows:
                found = await rows.fetch(
                    "SELECT owner FROM assist.memory_entries"
                    " UNION SELECT owner FROM assist.reminders"
                )
        finally:
            await con.close()
        return frozenset(r["owner"] for r in found)

    async def hold_occasions(self, now: datetime) -> int:
        con = await asyncpg.connect(self.dsn)
        try:
            async with _AllRows(con) as rows:
                # A rule on the end of a Flow run needs no delegation (ADR 0066).
                held = await rows.fetch(
                    "UPDATE assist.reminders r SET state = 'angehalten', changed_at = $1,"
                    " version = r.version + 1 WHERE r.trigger = 'anlass' AND r.state = ANY($2)"
                    " AND NOT EXISTS (SELECT 1 FROM assist.occasions o"
                    "  WHERE o.reminder_id = r.id AND o.operation = $3)"
                    " RETURNING r.id",
                    now,
                    list(DELIVERABLE),
                    RUN_END,
                )
                # Their open jobs go; renewing the delegation plans them anew.
                await rows.execute(
                    "DELETE FROM assist.timer_jobs WHERE fired_at IS NULL"
                    " AND reminder_id = ANY($1::uuid[])",
                    [r["id"] for r in held],
                )
        finally:
            await con.close()
        return len(held)

    async def catch_up(self, now: datetime) -> int:
        """Open delivery jobs for a due time before the restore deliver as caught up."""
        con = await asyncpg.connect(self.dsn)
        try:
            async with _AllRows(con) as rows:
                # A due job of the reminder's current due time, or a fallback whose
                # receipt `erasure-replay` did not bring back; states and times only.
                marked = await rows.fetch(
                    "UPDATE assist.timer_jobs j SET caught_up = true"
                    " FROM assist.reminders r"
                    " WHERE r.id = j.reminder_id AND j.fired_at IS NULL"
                    " AND COALESCE(j.serves, j.due_at) <= $1"
                    " AND ((j.kind = 'due' AND r.state = ANY($2)"
                    "       AND r.due_at = COALESCE(j.serves, j.due_at))"
                    "  OR (j.kind = 'fallback' AND NOT EXISTS ("
                    "       SELECT 1 FROM assist.reminder_deliveries d"
                    "       WHERE d.reminder_id = j.reminder_id AND d.attempt = 2"
                    "       AND d.status = 'zugestellt' AND date_trunc('second', d.due_at)"
                    "         = date_trunc('second', COALESCE(j.serves, j.due_at)))))"
                    " RETURNING j.reminder_id",
                    now,
                    list(DELIVERABLE),
                )
        finally:
            await con.close()
        return len({r["reminder_id"] for r in marked})

    def target(self) -> Restored:
        return Restored(
            memory=DbShared(self.dsn, actor="assist-migrate"),
            reminders=DbReminders(self.dsn),
            seq=DbSeq(self.dsn),
            owners=self.owners,
        )
