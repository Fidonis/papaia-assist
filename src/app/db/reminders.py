"""Reminders and due jobs in assist-db (migration 0018, ADR 0041).

`DbReminders` is the store of assist-api: every statement on a reminder runs in
a transaction of its owner, so the row rule shows no other person's. The owner
of a due job comes from the job row, which only assist-api reads in full.

`DbTimerJobs` is all the due service has: id, kind and due time of open jobs,
taken with `FOR UPDATE SKIP LOCKED`, so a second instance passes over the jobs
the first one works on and no job goes out twice at once. A job is marked only
after assist-api took it; a crash rolls the mark back and the job comes again.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import asyncpg

from app.core.delivery import Ref, parse_refs
from app.core.reminders import (
    ACTIVE,
    BATCH,
    DELIVERABLE,
    EARLY_S,
    ENDED,
    LATE_S,
    MAX_ACTIVE,
    OPEN,
    REPLAY_S,
    RUN_END,
    TEXT_PERSONAL,
    Due,
    Job,
    Outcome,
    Reminder,
    ReminderError,
    Send,
    Step,
    Watch,
    check_label,
    stamp,
)

# A reminder with its last delivery; the row rule keeps it to the person.
_SELECT = (
    "SELECT r.id, r.owner, r.text, r.due_at, r.tz, r.state, r.recurrence, r.version,"
    " r.trigger, r.changed_at, r.refs, r.label, r.opened_at, d.at AS delivered_at, d.channel,"
    " d.late,"
    " d.caught_up"
    " FROM assist.reminders r LEFT JOIN LATERAL ("
    "  SELECT at, channel, late, caught_up FROM assist.reminder_deliveries"
    "  WHERE reminder_id = r.id AND status = 'zugestellt' ORDER BY at DESC LIMIT 1) d ON true"
)


def _reminder(row: asyncpg.Record) -> Reminder:
    return Reminder(
        row["id"].hex,
        row["owner"],
        row["text"],
        row["due_at"],
        row["tz"],
        row["state"],
        recurrence=row["recurrence"],
        version=row["version"],
        trigger=row["trigger"],
        changed_at=row["changed_at"],
        delivered_at=row["delivered_at"],
        channel=row["channel"],
        late=bool(row["late"]),
        refs=_refs(row["refs"]),
        opened_at=row["opened_at"],
        caught_up=bool(row["caught_up"]),
        label=row["label"],
    )


def _refs(raw: object) -> tuple[Ref, ...]:
    return parse_refs(json.loads(raw) if isinstance(raw, str) else raw)


def _refs_json(refs: tuple[Ref, ...]) -> str:
    return json.dumps([r.to_json() for r in refs])


async def _plan_jobs(
    con: asyncpg.Connection,
    rid: uuid.UUID,
    owner: str,
    due_at: datetime | None,
    keep_until: datetime | None,
) -> None:
    """Drop the open jobs of a reminder and add the due and retention jobs of a step."""
    await con.execute(
        "DELETE FROM assist.timer_jobs WHERE (reminder_id = $1 OR retires = $1)"
        " AND fired_at IS NULL",
        rid,
    )
    if due_at is not None:
        await con.execute(
            "INSERT INTO assist.timer_jobs (job_id, reminder_id, owner, kind, due_at)"
            " VALUES ($1, $2, $3, 'due', $4)",
            uuid.uuid4(),
            rid,
            owner,
            due_at,
        )
    if keep_until is not None:
        await con.execute(
            "INSERT INTO assist.timer_jobs (job_id, retires, owner, kind, due_at)"
            " VALUES ($1, $2, $3, 'retention', $4)",
            uuid.uuid4(),
            rid,
            owner,
            keep_until,
        )


def _uuid(job_id: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(hex=job_id)
    except ValueError:
        return None


class DbReminders:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    @asynccontextmanager
    async def _as(self, person: str) -> AsyncIterator[asyncpg.Connection]:
        if not person:
            raise ValueError("a reminder always has its person")
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                yield con
        finally:
            await con.close()

    async def create(  # noqa: PLR0913 - one reminder with its parts
        self,
        owner: str,
        text: str,
        due_at: datetime,
        tz: str,
        *,
        max_active: int,
        recurrence: str = "none",
        refs: tuple[Ref, ...] = (),
        label: str = TEXT_PERSONAL,
    ) -> Reminder:
        check_label(label, refs)
        rid = uuid.uuid4()
        async with self._as(owner) as con:
            # One saving at a time per person keeps the limit exact.
            await con.execute("SELECT pg_advisory_xact_lock(hashtext('reminders:' || $1))", owner)
            count = await con.fetchval(
                "SELECT count(*) FROM assist.reminders WHERE owner = $1 AND state = ANY($2)",
                owner,
                list(OPEN),
            )
            if count >= max_active:
                raise ReminderError("ASSIST-REMINDER-LIMIT")
            await con.execute(
                "INSERT INTO assist.reminders"
                " (id, owner, text, due_at, tz, recurrence, refs, label)"
                " VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8)",
                rid,
                owner,
                text,
                due_at,
                tz,
                recurrence,
                _refs_json(refs),
                label,
            )
            await con.execute(
                "INSERT INTO assist.timer_jobs (job_id, reminder_id, owner, kind, due_at)"
                " VALUES ($1, $2, $3, 'due', $4)",
                uuid.uuid4(),
                rid,
                owner,
                due_at,
            )
        return Reminder(
            rid.hex, owner, text, due_at, tz, recurrence=recurrence, refs=refs, label=label
        )

    async def active(self, owner: str) -> list[Reminder]:
        async with self._as(owner) as con:
            rows = await con.fetch(
                "SELECT id, text, due_at, tz, state FROM assist.reminders"
                " WHERE owner = $1 AND state = ANY($2) ORDER BY due_at",
                owner,
                list(ACTIVE),
            )
        return [
            Reminder(r["id"].hex, owner, r["text"], r["due_at"], r["tz"], r["state"]) for r in rows
        ]

    async def listing(self, owner: str) -> list[Reminder]:
        async with self._as(owner) as con:
            rows = await con.fetch(f"{_SELECT} WHERE r.owner = $1 ORDER BY r.due_at, r.id", owner)
        return [_reminder(r) for r in rows]

    async def get(self, owner: str, rid: str) -> Reminder | None:
        key = _uuid(rid)
        if key is None:
            return None
        async with self._as(owner) as con:
            row = await con.fetchrow(f"{_SELECT} WHERE r.id = $1 AND r.owner = $2", key, owner)
        return None if row is None else _reminder(row)

    async def apply(
        self, owner: str, rid: str, version: int, step: Step, *, now: datetime
    ) -> Reminder:
        key = _uuid(rid)
        if key is None:
            raise ReminderError("ASSIST-REMINDER-UNKNOWN")
        async with self._as(owner) as con:
            found = await con.fetchval(
                "SELECT version FROM assist.reminders WHERE id = $1 AND owner = $2 FOR UPDATE",
                key,
                owner,
            )
            if found is None:
                raise ReminderError("ASSIST-REMINDER-UNKNOWN")
            if found != version:
                raise ReminderError("ASSIST-REMINDER-STALE")
            await con.execute(
                "UPDATE assist.reminders SET state = $2, due_at = $3, text = $4,"
                " recurrence = $5, tz = COALESCE(NULLIF($6, ''), tz), changed_at = $7,"
                " version = version + 1 WHERE id = $1",
                key,
                step.state,
                step.due_at,
                step.text,
                step.recurrence,
                step.tz,
                now,
            )
            await _plan_jobs(
                con, key, owner, step.due_at if step.schedule else None, step.keep_until
            )
            row = await con.fetchrow(f"{_SELECT} WHERE r.id = $1", key)
        return _reminder(row)

    async def delete(self, owner: str, rid: str) -> bool:
        key = _uuid(rid)
        if key is None:
            return False
        # Jobs and deliveries follow by the foreign key.
        async with self._as(owner) as con:
            gone = await con.fetchval(
                "DELETE FROM assist.reminders WHERE id = $1 AND owner = $2 RETURNING 1", key, owner
            )
        return gone is not None

    async def retire(self, job_id: str, now: datetime) -> tuple[Outcome, str | None]:
        jid = _uuid(job_id)
        if jid is None:
            return "settled", None
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                job = await con.fetchrow(
                    "SELECT retires, owner, due_at FROM assist.timer_jobs"
                    " WHERE job_id = $1 AND kind = 'retention'",
                    jid,
                )
                if job is None:
                    return "settled", None
                if job["due_at"] > now + timedelta(seconds=EARLY_S):
                    return "early", None
                await con.execute("SELECT set_config('assist.principal', $1, true)", job["owner"])
                gone = await con.fetchval(
                    "DELETE FROM assist.reminders WHERE id = $1 AND owner = $2"
                    " AND state = ANY($3) RETURNING 1",
                    job["retires"],
                    job["owner"],
                    list(ENDED),
                )
        finally:
            await con.close()
        owner: str = job["owner"]
        return "settled", owner if gone else None

    async def erase(self, owner: str) -> int:
        # Jobs and deliveries follow by the foreign key; the row rule keeps it to the owner.
        async with self._as(owner) as con:
            rows = await con.fetch(
                "DELETE FROM assist.reminders WHERE owner = $1 RETURNING id", owner
            )
        return len(rows)

    @asynccontextmanager
    async def _job(
        self, job_id: str, kind: str, now: datetime
    ) -> AsyncIterator[tuple[asyncpg.Connection | None, asyncpg.Record | None, Outcome | None]]:
        """The job of `kind` with its reminder, under the job's owner; or the outcome."""
        jid = _uuid(job_id)
        if jid is None:
            yield None, None, "settled"
            return
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                job = await con.fetchrow(
                    "SELECT reminder_id, owner, due_at, COALESCE(serves, due_at) AS serves,"
                    " caught_up FROM assist.timer_jobs WHERE job_id = $1 AND kind = $2",
                    jid,
                    kind,
                )
                if job is None:
                    yield None, None, "settled"
                    return
                if job["due_at"] > now + timedelta(seconds=EARLY_S):
                    yield None, None, "early"
                    return
                await con.execute("SELECT set_config('assist.principal', $1, true)", job["owner"])
                yield con, job, None
        finally:
            await con.close()

    @staticmethod
    async def _reminder_of(
        con: asyncpg.Connection, job: asyncpg.Record, now: datetime, attempt: int
    ) -> tuple[asyncpg.Record | None, Due | None]:
        r = await con.fetchrow(
            "SELECT id, text, tz, state, due_at, recurrence, refs, label, changed_at, opened_at"
            " FROM assist.reminders WHERE id = $1",
            job["reminder_id"],
        )
        if r is None:
            return None, None
        # The fallback is planned, not late: it names the due time anyway.
        late = attempt == 1 and (now - job["serves"]).total_seconds() > LATE_S
        due = Due(
            r["id"].hex,
            job["owner"],
            r["text"],
            job["serves"],
            r["tz"],
            late,
            attempt=attempt,
            recurrence=r["recurrence"],
            refs=_refs(r["refs"]),
            caught_up=bool(job["caught_up"]),
            label=r["label"],
        )
        return r, due

    @staticmethod
    async def _delivered_at(con: asyncpg.Connection, key: str) -> datetime | None:
        at: datetime | None = await con.fetchval(
            "SELECT at FROM assist.reminder_deliveries WHERE idempotency_key = $1", key
        )
        return at

    async def due(self, job_id: str, now: datetime) -> Due | Outcome:
        async with self._job(job_id, "due", now) as (con, job, outcome):
            if con is None or job is None:
                return outcome or "settled"
            r, due = await self._reminder_of(con, job, now, 1)
            # A job of an older time (changed meanwhile) delivers nothing.
            if r is None or due is None or r["state"] not in DELIVERABLE:
                return "settled"
            if r["due_at"] != job["serves"] or await self._delivered_at(con, due.key):
                return "settled"
            return due

    async def fallback(self, job_id: str, now: datetime) -> Due | Outcome:
        async with self._job(job_id, "fallback", now) as (con, job, outcome):
            if con is None or job is None:
                return outcome or "settled"
            r, due = await self._reminder_of(con, job, now, 2)
            if r is None or due is None or await self._delivered_at(con, due.key):
                return "settled"
            first = await self._delivered_at(con, replace(due, attempt=1).key)
            # Opened, done, snoozed or changed since the first delivery: nothing more.
            if first is None or r["state"] in ENDED or r["changed_at"] > first:
                return "settled"
            if r["opened_at"] is not None and r["opened_at"] >= first:
                return "settled"
            return due

    async def defer(self, due: Due, kind: str, until: datetime) -> None:
        async with self._as(due.owner) as con:
            await con.execute(
                "INSERT INTO assist.timer_jobs"
                " (job_id, reminder_id, owner, kind, due_at, serves, caught_up)"
                " VALUES ($1, $2, $3, $4, $5, $6, $7)",
                uuid.uuid4(),
                uuid.UUID(hex=due.reminder_id),
                due.owner,
                kind,
                until,
                due.due_at,
                due.caught_up,
            )

    async def delivered(  # noqa: PLR0913 - a delivery with what follows it
        self,
        due: Due,
        *,
        channel: str,
        now: datetime,
        next_at: datetime | None = None,
        fallback_at: datetime | None = None,
    ) -> None:
        rid = uuid.UUID(hex=due.reminder_id)
        async with self._as(due.owner) as con:
            await con.execute(
                "INSERT INTO assist.reminder_deliveries (reminder_id, due_at, attempt, channel,"
                " idempotency_key, status, late, at, caught_up)"
                " VALUES ($1, $2, $3, $4, $5, 'zugestellt', $6, $7, $8)"
                " ON CONFLICT (idempotency_key) DO NOTHING",
                rid,
                due.due_at,
                due.attempt,
                channel,
                due.key,
                due.late,
                now,
                due.caught_up,
            )
            if due.attempt > 1:
                # The fallback delivery changes nothing else of the reminder.
                return
            if fallback_at is not None:
                await con.execute(
                    "INSERT INTO assist.timer_jobs"
                    " (job_id, reminder_id, owner, kind, due_at, serves)"
                    " VALUES ($1, $2, $3, 'fallback', $4, $5)",
                    uuid.uuid4(),
                    rid,
                    due.owner,
                    fallback_at,
                    due.due_at,
                )
            if next_at is None:
                await con.execute(
                    "UPDATE assist.reminders SET state = 'zugestellt', changed_at = $2,"
                    " version = version + 1 WHERE id = $1 AND state = ANY($3)",
                    rid,
                    now,
                    list(DELIVERABLE),
                )
                return
            # A repeating reminder is planned again for its next moment (ASS-20-A1).
            planned = await con.fetchval(
                "UPDATE assist.reminders SET state = 'geplant', due_at = $3, changed_at = $2,"
                " version = version + 1 WHERE id = $1 AND state = ANY($4) RETURNING 1",
                rid,
                now,
                next_at,
                list(DELIVERABLE),
            )
            if planned:
                await con.execute(
                    "INSERT INTO assist.timer_jobs (job_id, reminder_id, owner, kind, due_at)"
                    " VALUES ($1, $2, $3, 'due', $4)",
                    uuid.uuid4(),
                    rid,
                    due.owner,
                    next_at,
                )

    async def opened(self, owner: str, shown: Mapping[str, datetime], now: datetime) -> None:
        pairs = [(k, at) for k, at in ((_uuid(rid), at) for rid, at in shown.items()) if k]
        if not pairs:
            return
        async with self._as(owner) as con:
            await con.execute(
                # Only the latest delivery, by the line of the due time it serves, and
                # only while not yet opened: a window that polls writes nothing more.
                "UPDATE assist.reminders r SET opened_at = $4"
                " FROM unnest($2::uuid[], $3::timestamptz[]) AS s(id, due_at),"
                " LATERAL (SELECT d.at, d.due_at FROM assist.reminder_deliveries d"
                "  WHERE d.reminder_id = s.id AND d.status = 'zugestellt'"
                "  ORDER BY d.at DESC, d.attempt DESC LIMIT 1) l"
                " WHERE r.owner = $1 AND r.id = s.id AND l.due_at = s.due_at"
                " AND (r.opened_at IS NULL OR r.opened_at < l.at)",
                owner,
                [k for k, _ in pairs],
                [at for _, at in pairs],
                now,
            )

    async def mail_claim(self, due: Due, now: datetime) -> bool:
        async with self._as(due.owner) as con:
            # A claim is a row of its own key and state `versand`, never a delivery;
            # only one the relay refused (`abgewiesen`) is taken again. The row rule
            # of the reminder keeps it to its owner.
            claimed = await con.fetchval(
                "INSERT INTO assist.reminder_deliveries"
                " (reminder_id, due_at, attempt, channel, idempotency_key, status, late, at)"
                " SELECT r.id, $2, $3, 'mail', $4, 'versand', $5, $6 FROM assist.reminders r"
                " WHERE r.id = $1"
                " ON CONFLICT (idempotency_key) DO UPDATE SET status = 'versand', at = $6"
                " WHERE assist.reminder_deliveries.status = 'abgewiesen'"
                " RETURNING 1",
                uuid.UUID(hex=due.reminder_id),
                due.due_at,
                due.attempt,
                f"{due.key}:mail",
                due.late,
                now,
            )
        return bool(claimed)

    async def mail_failed(self, due: Due) -> None:
        async with self._as(due.owner) as con:
            await con.execute(
                "UPDATE assist.reminder_deliveries d SET status = 'abgewiesen'"
                " WHERE d.idempotency_key = $1 AND d.status = 'versand'"
                " AND d.reminder_id IN (SELECT id FROM assist.reminders)",
                f"{due.key}:mail",
            )

    async def seen(self, webhook_id: str, now: datetime) -> bool:
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute(
                    "DELETE FROM assist.inlet_seen WHERE at < $1",
                    now - timedelta(seconds=REPLAY_S),
                )
                first = await con.fetchval(
                    "INSERT INTO assist.inlet_seen (webhook_id, at) VALUES ($1, $2)"
                    " ON CONFLICT (webhook_id) DO NOTHING RETURNING 1",
                    webhook_id,
                    now,
                )
        finally:
            await con.close()
        return first is None

    # -- rules on an occasion (migration 0024, ADR 0047) ----------------------------

    async def create_occasion(  # noqa: PLR0913 - one rule with its parts
        self,
        owner: str,
        text: str,
        occasion: Mapping[str, Any],
        tz: str,
        *,
        check_at: datetime,
        max_active: int = MAX_ACTIVE,
    ) -> Reminder:
        rid = uuid.uuid4()
        async with self._as(owner) as con:
            await con.execute("SELECT pg_advisory_xact_lock(hashtext('reminders:' || $1))", owner)
            count = await con.fetchval(
                "SELECT count(*) FROM assist.reminders WHERE owner = $1 AND state = ANY($2)",
                owner,
                list(OPEN),
            )
            if count >= max_active:
                raise ReminderError("ASSIST-REMINDER-LIMIT")
            await con.execute(
                "INSERT INTO assist.reminders (id, owner, text, trigger, due_at, tz)"
                " VALUES ($1, $2, $3, 'anlass', $4, $5)",
                rid,
                owner,
                text,
                check_at,
                tz,
            )
            await con.execute(
                "INSERT INTO assist.occasions"
                " (reminder_id, owner, integration, operation, condition, mode, watermark)"
                " VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7::text::timestamptz)",
                rid,
                owner,
                occasion["integration"],
                occasion["operation"],
                json.dumps(occasion["condition"]),
                occasion["mode"],
                occasion["watermark"],
            )
            await con.execute(
                "INSERT INTO assist.timer_jobs (job_id, reminder_id, owner, kind, due_at)"
                " VALUES ($1, $2, $3, 'occasion_check', $4)",
                uuid.uuid4(),
                rid,
                owner,
                check_at,
            )
        return Reminder(rid.hex, owner, text, check_at, tz, trigger="anlass")

    # -- rules on the end of a Flow run (migration 0038, ADR 0066) -----------------

    async def create_run_watch(  # noqa: PLR0913 - one rule with its parts
        self,
        owner: str,
        text: str,
        occasion: Mapping[str, Any],
        tz: str,
        *,
        now: datetime,
        max_active: int = MAX_ACTIVE,
    ) -> Reminder:
        rid = uuid.uuid4()
        async with self._as(owner) as con:
            await con.execute("SELECT pg_advisory_xact_lock(hashtext('reminders:' || $1))", owner)
            count = await con.fetchval(
                "SELECT count(*) FROM assist.reminders WHERE owner = $1 AND state = ANY($2)",
                owner,
                list(OPEN),
            )
            if count >= max_active:
                raise ReminderError("ASSIST-REMINDER-LIMIT")
            await con.execute(
                "INSERT INTO assist.reminders (id, owner, text, trigger, due_at, tz)"
                " VALUES ($1, $2, $3, 'anlass', $4, $5)",
                rid,
                owner,
                text,
                now,
                tz,
            )
            # No job: the notice of Flow about the end of the run plans the due job.
            await con.execute(
                "INSERT INTO assist.occasions"
                " (reminder_id, owner, integration, operation, condition, mode, watermark)"
                " VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7::text::timestamptz)",
                rid,
                owner,
                occasion["integration"],
                occasion["operation"],
                json.dumps(occasion["condition"]),
                occasion["mode"],
                occasion["watermark"],
            )
        return Reminder(rid.hex, owner, text, now, tz, trigger="anlass")

    async def run_ended(self, owner: str, ref: Ref, *, now: datetime) -> list[str]:
        async with self._as(owner) as con:
            due = await con.fetch(
                "UPDATE assist.reminders r SET state = 'faellig', due_at = $3, refs = $4::jsonb,"
                " changed_at = $3, version = r.version + 1"
                " FROM assist.occasions o"
                " WHERE o.reminder_id = r.id AND r.owner = $1 AND r.trigger = 'anlass'"
                " AND r.state = 'geplant' AND o.operation = $5 AND o.integration = $6"
                " AND o.condition = jsonb_build_object('run', $2::text)"
                " RETURNING r.id",
                owner,
                ref.resource_id,
                now,
                _refs_json((ref,)),
                RUN_END,
                ref.catalog_id,
            )
            ids = [row["id"] for row in due]
            if ids:
                await con.execute(
                    "DELETE FROM assist.timer_jobs WHERE reminder_id = ANY($1::uuid[])"
                    " AND fired_at IS NULL",
                    ids,
                )
                await con.executemany(
                    "INSERT INTO assist.timer_jobs (job_id, reminder_id, owner, kind, due_at)"
                    " VALUES ($1, $2, $3, 'due', $4)",
                    [(uuid.uuid4(), rid, owner, now) for rid in ids],
                )
        return [rid.hex for rid in ids]

    async def watch(self, job_id: str, now: datetime) -> Watch | Outcome:
        jid = _uuid(job_id)
        if jid is None:
            return "settled"
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                job = await con.fetchrow(
                    "SELECT reminder_id, owner, due_at FROM assist.timer_jobs"
                    " WHERE job_id = $1 AND kind = 'occasion_check'",
                    jid,
                )
                if job is None:
                    return "settled"
                if job["due_at"] > now + timedelta(seconds=EARLY_S):
                    return "early"
                await con.execute("SELECT set_config('assist.principal', $1, true)", job["owner"])
                row = await con.fetchrow(
                    "SELECT r.id, r.text, r.tz, r.state, r.due_at, r.version, o.integration,"
                    " o.operation, o.condition, o.mode, o.watermark"
                    " FROM assist.reminders r JOIN assist.occasions o ON o.reminder_id = r.id"
                    " WHERE r.id = $1",
                    job["reminder_id"],
                )
        finally:
            await con.close()
        if row is None or row["state"] != "geplant" or row["due_at"] != job["due_at"]:
            return "settled"
        occasion = {
            "integration": row["integration"],
            "operation": row["operation"],
            "condition": json.loads(row["condition"]),
            "mode": row["mode"],
            "watermark": stamp(row["watermark"]),
        }
        return Watch(row["id"].hex, job["owner"], row["text"], row["tz"], occasion, row["version"])

    async def seen_resource(self, owner: str, rid: str, resource_id: str) -> bool:
        key = _uuid(rid)
        if key is None:
            return False
        async with self._as(owner) as con:
            found = await con.fetchval(
                "SELECT 1 FROM assist.occasion_seen WHERE reminder_id = $1 AND resource_id = $2",
                key,
                resource_id,
            )
        return found is not None

    async def occasion_delivered(  # noqa: PLR0913 - one line with its marks
        self, w: Watch, resource_id: str, marker: str, *, key: str, now: datetime, end: bool
    ) -> None:
        rid = uuid.UUID(hex=w.reminder_id)
        async with self._as(w.owner) as con:
            await con.execute(
                "INSERT INTO assist.occasion_seen"
                " (reminder_id, owner, resource_id, version_marker, at)"
                " VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING",
                rid,
                w.owner,
                resource_id,
                marker,
                now,
            )
            await con.execute(
                "INSERT INTO assist.reminder_deliveries"
                " (reminder_id, due_at, attempt, channel, idempotency_key, status, late, at)"
                " VALUES ($1, $2, 1, 'chat', $3, 'zugestellt', false, $2)"
                " ON CONFLICT (idempotency_key) DO NOTHING",
                rid,
                now,
                key,
            )
            if end:
                await con.execute(
                    "UPDATE assist.reminders SET state = 'zugestellt', changed_at = $2,"
                    " version = version + 1 WHERE id = $1 AND state = 'geplant'",
                    rid,
                    now,
                )
                await con.execute(
                    "DELETE FROM assist.timer_jobs WHERE reminder_id = $1 AND fired_at IS NULL"
                    " AND kind = 'occasion_check' AND due_at > $2",
                    rid,
                    now,
                )

    async def checked(
        self, w: Watch, *, watermark: str, next_at: datetime | None, now: datetime
    ) -> None:
        rid = uuid.UUID(hex=w.reminder_id)
        async with self._as(w.owner) as con:
            await con.execute(
                "UPDATE assist.occasions SET watermark = $2::text::timestamptz"
                " WHERE reminder_id = $1",
                rid,
                watermark,
            )
            if next_at is None:
                return
            planned = await con.fetchval(
                "UPDATE assist.reminders SET due_at = $2 WHERE id = $1 AND state = 'geplant'"
                " RETURNING 1",
                rid,
                next_at,
            )
            if planned:
                await con.execute(
                    "INSERT INTO assist.timer_jobs (job_id, reminder_id, owner, kind, due_at)"
                    " VALUES ($1, $2, $3, 'occasion_check', $4)",
                    uuid.uuid4(),
                    rid,
                    w.owner,
                    next_at,
                )

    async def hold(self, w: Watch, *, now: datetime) -> bool:
        rid = uuid.UUID(hex=w.reminder_id)
        async with self._as(w.owner) as con:
            held = await con.fetchval(
                "UPDATE assist.reminders SET state = 'angehalten', changed_at = $2,"
                " version = version + 1 WHERE id = $1 AND state = 'geplant' RETURNING 1",
                rid,
                now,
            )
            if held:
                # The job in work stays with the due service, which marks it.
                await con.execute(
                    "DELETE FROM assist.timer_jobs WHERE reminder_id = $1 AND fired_at IS NULL"
                    " AND due_at > $2",
                    rid,
                    now,
                )
        return held is not None

    async def release_occasions(self, owner: str, *, now: datetime, check_at: datetime) -> int:
        async with self._as(owner) as con:
            released = await con.fetch(
                "UPDATE assist.reminders SET state = 'geplant', due_at = $2, changed_at = $3,"
                " version = version + 1"
                " WHERE owner = $1 AND trigger = 'anlass' AND state = 'angehalten' RETURNING id",
                owner,
                check_at,
                now,
            )
            ids = [r["id"] for r in released]
            if ids:
                await con.execute(
                    "DELETE FROM assist.timer_jobs WHERE reminder_id = ANY($1::uuid[])"
                    " AND fired_at IS NULL",
                    ids,
                )
                await con.executemany(
                    "INSERT INTO assist.timer_jobs (job_id, reminder_id, owner, kind, due_at)"
                    " VALUES ($1, $2, $3, 'occasion_check', $4)",
                    [(uuid.uuid4(), rid, owner, check_at) for rid in ids],
                )
        return len(ids)


class DbTimerJobs:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def fire_due(self, now: datetime, send: Send, *, limit: int = BATCH) -> int:
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                rows = await con.fetch(
                    "SELECT job_id, kind, due_at FROM assist.timer_jobs"
                    " WHERE fired_at IS NULL AND due_at <= $1"
                    " ORDER BY due_at LIMIT $2 FOR UPDATE SKIP LOCKED",
                    now,
                    limit,
                )
                fired = 0
                for row in rows:
                    if await send(Job(row["job_id"].hex, row["kind"], row["due_at"])):
                        await con.execute(
                            "UPDATE assist.timer_jobs SET fired_at = $2 WHERE job_id = $1",
                            row["job_id"],
                            now,
                        )
                        fired += 1
        finally:
            await con.close()
        return fired
