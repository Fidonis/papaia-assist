"""Room memory and room reminders in assist-db (migration 0034, ADR 0058).

Every statement of a person runs in a transaction that names her first: the
row rule then shows and writes rows of a room only while she is a member. A
due job has no person; it is read through `assist.room_job`, which reads the
members of that moment.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import asyncpg

from app.core.delivery import Ref, parse_refs
from app.core.room_memory import RoomEntry
from app.core.room_reminders import ROOM_DUE, RoomDue, RoomReminder


def _ts(at: int) -> datetime:
    return datetime.fromtimestamp(at, UTC)


def _refs(raw: object) -> tuple[Ref, ...]:
    try:
        return parse_refs(json.loads(raw) if isinstance(raw, str) else raw)
    except ValueError:
        return ()  # an unreadable reference opens nothing


def _refs_json(refs: tuple[Ref, ...]) -> str:
    return json.dumps([r.to_json() for r in refs])


class _AsPerson:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    @asynccontextmanager
    async def _as(self, person: str) -> AsyncIterator[asyncpg.Connection]:
        if not person:
            raise ValueError("a room is always used by a person")
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                yield con
        finally:
            await con.close()


def _entry(r: asyncpg.Record) -> RoomEntry:
    return RoomEntry(
        r["id"],
        r["room"],
        r["body"],
        r["created_by"],
        int(r["created_at"]),
        int(r["origin_seq"]),
        _refs(r["refs"]),
        r["changed_by"],
        int(r["changed_at"]),
        int(r["version"]),
    )


class DbRoomMemory(_AsPerson):
    async def add(self, actor: str, entry: RoomEntry, *, limit: int) -> bool:
        async with self._as(actor) as con:
            # The room's lock: two entries at once cannot pass the limit together.
            await con.execute("SELECT 1 FROM assist.rooms WHERE id = $1 FOR UPDATE", entry.room)
            held = await con.fetchval(
                "SELECT count(*) FROM assist.room_memory WHERE room = $1", entry.room
            )
            if int(held or 0) >= limit:
                return False
            # The same wish again (one id): kept once, nothing changes.
            await con.execute(
                "INSERT INTO assist.room_memory"
                " (id, room, body, refs, origin_seq, created_by, created_at)"
                " VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7) ON CONFLICT (id) DO NOTHING",
                entry.id,
                entry.room,
                entry.text,
                _refs_json(entry.refs),
                entry.origin_seq,
                entry.created_by,
                _ts(entry.created_at),
            )
        return True

    async def entries(self, room_id: str, viewer: str) -> list[RoomEntry]:
        async with self._as(viewer) as con:
            rows = await con.fetch(
                "SELECT id, room, body, refs, origin_seq, created_by,"
                " extract(epoch FROM created_at)::bigint AS created_at, changed_by,"
                " coalesce(extract(epoch FROM changed_at)::bigint, 0) AS changed_at, version"
                " FROM assist.room_memory WHERE room = $1 ORDER BY created_at DESC, id",
                room_id,
            )
        return [_entry(r) for r in rows]

    async def change(
        self, room_id: str, actor: str, entry_id: str, *, text: str, version: int, at: int
    ) -> RoomEntry | None:
        async with self._as(actor) as con:
            row = await con.fetchrow(
                "UPDATE assist.room_memory SET body = $4, changed_by = $5, changed_at = $6,"
                " version = version + 1 WHERE room = $1 AND id = $2 AND version = $3"
                " RETURNING id, room, body, refs, origin_seq, created_by,"
                " extract(epoch FROM created_at)::bigint AS created_at, changed_by,"
                " coalesce(extract(epoch FROM changed_at)::bigint, 0) AS changed_at, version",
                room_id,
                entry_id,
                version,
                text,
                actor,
                _ts(at),
            )
        return None if row is None else _entry(row)

    async def delete(self, room_id: str, actor: str, entry_id: str) -> bool:
        async with self._as(actor) as con:
            done = await con.execute(
                "DELETE FROM assist.room_memory WHERE room = $1 AND id = $2", room_id, entry_id
            )
        return str(done).endswith(" 1")


def _hex(value: object) -> str:
    """The uuid column's value as 32 hex characters, the one form pages and routes use."""
    return value.hex if isinstance(value, uuid.UUID) else uuid.UUID(str(value)).hex


def _reminder(r: asyncpg.Record) -> RoomReminder:
    return RoomReminder(
        _hex(r["id"]),
        r["room"],
        r["body"],
        r["due_at"],
        r["tz"],
        r["created_by"],
        r["state"],
        _refs(r["refs"]),
        r["changed_by"],
        r["changed_at"],
    )


def _due_of(d: Mapping[str, Any], job_id: str) -> RoomDue:
    """What `assist.room_job` returned, with the reminder's id as 32 hex characters."""
    r = RoomReminder(
        _hex(d["id"]),
        str(d["room"]),
        str(d["body"]),
        _ts(int(d["due_at"])),
        str(d["tz"]),
        str(d["created_by"]),
        str(d["state"]),
        _refs(d["refs"]),
    )
    members = frozenset(str(m) for m in d["members"])
    return RoomDue(r, str(d["room_name"]), members, str(d["kind"]), str(d["person"]), job_id)


class DbRoomReminders(_AsPerson):
    async def create(self, actor: str, r: RoomReminder, *, limit: int) -> bool:
        async with self._as(actor) as con:
            await con.execute("SELECT 1 FROM assist.rooms WHERE id = $1 FOR UPDATE", r.room)
            planned = await con.fetchval(
                "SELECT count(*) FROM assist.room_reminders WHERE room = $1 AND state = 'geplant'",
                r.room,
            )
            if int(planned or 0) >= limit:
                return False
            kept = await con.fetchval(
                "INSERT INTO assist.room_reminders (id, room, body, refs, due_at, tz, created_by)"
                " VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7) ON CONFLICT (id) DO NOTHING"
                " RETURNING id",
                uuid.UUID(r.id),
                r.room,
                r.text,
                _refs_json(r.refs),
                r.due_at,
                r.tz,
                actor,
            )
            if kept is None:
                return True  # the same wish again: kept once, with its one job
            await con.execute(
                "INSERT INTO assist.timer_jobs (job_id, room_reminder, owner, kind, due_at)"
                " VALUES ($1, $2, $3, $4, $5)",
                uuid.uuid4(),
                uuid.UUID(r.id),
                actor,
                ROOM_DUE,
                r.due_at,
            )
        return True

    async def listing(self, room_id: str, viewer: str) -> list[RoomReminder]:
        async with self._as(viewer) as con:
            rows = await con.fetch(
                "SELECT id, room, body, refs, due_at, tz, state, created_by, changed_by,"
                " changed_at FROM assist.room_reminders WHERE room = $1 ORDER BY due_at, id",
                room_id,
            )
        return [_reminder(r) for r in rows]

    async def cancel(self, room_id: str, actor: str, rid: str, at: datetime) -> RoomReminder | None:
        try:
            key = uuid.UUID(rid)
        except ValueError:
            return None
        async with self._as(actor) as con:
            row = await con.fetchrow(
                "UPDATE assist.room_reminders SET state = 'abgesagt', changed_by = $3,"
                " changed_at = $4 WHERE room = $1 AND id = $2 AND state = 'geplant'"
                " RETURNING id, room, body, refs, due_at, tz, state, created_by, changed_by,"
                " changed_at",
                room_id,
                key,
                actor,
                at,
            )
            if row is None:
                return None
            await con.execute(
                "DELETE FROM assist.timer_jobs WHERE room_reminder = $1 AND fired_at IS NULL", key
            )
        return _reminder(row)

    async def due(self, job_id: str) -> RoomDue | None:
        try:
            key = uuid.UUID(job_id)
        except ValueError:
            return None
        con = await asyncpg.connect(self.dsn)
        try:
            raw = await con.fetchval("SELECT assist.room_job($1)", key)
        finally:
            await con.close()
        if raw is None:
            return None
        return _due_of(json.loads(raw) if isinstance(raw, str) else raw, job_id)

    async def delivered(self, due: RoomDue, at: datetime) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            await con.execute("SELECT assist.room_job_done($1, $2)", uuid.UUID(due.job_id), at)
        finally:
            await con.close()

    async def notice_later(self, due: RoomDue, person: str, at: datetime) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            await con.execute(
                "SELECT assist.room_notice_later($1, $2, $3)", uuid.UUID(due.job_id), person, at
            )
        finally:
            await con.close()

    async def unclaim(self, key: str) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            await con.execute("DELETE FROM assist.room_mail_claims WHERE key = $1", key)
        finally:
            await con.close()

    async def claim(self, key: str) -> bool:
        con = await asyncpg.connect(self.dsn)
        try:
            done = await con.execute(
                "INSERT INTO assist.room_mail_claims (key) VALUES ($1) ON CONFLICT DO NOTHING", key
            )
        finally:
            await con.close()
        return str(done).endswith(" 1")
