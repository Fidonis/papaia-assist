"""Shared state of assist-api and assist-core in assist-db (ADR 0019).

Each service connects with its own role; the grants of migration 0009 decide
what it may do. Memory rows are visible only to the person set in
`assist.principal` for the transaction (AR-10). Reads and actions go into the
governance chain through `assist.gov_append`, without content (SE-52).
Every operation on a memory entry writes its line of the person's log and
its audit row into the outbox in the transaction of the operation (ADR 0051).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import asyncpg

from app.core.content import DataClass
from app.core.memory import MemoryEntry, SourceRef
from app.core.memory_log import LOG_MAX, LogLine, Note
from app.core.shared import ACTION, MARKS_KEPT, ME_ACTIONS, READ
from app.db.audit_outbox import Outbox


def _epoch(value: datetime | None) -> int | None:
    return None if value is None else int(value.timestamp())


def _ts(value: float | None) -> datetime | None:
    return None if value is None else datetime.fromtimestamp(value, UTC)


def _refs(raw: str) -> tuple[SourceRef, ...]:
    return tuple(SourceRef.from_json(r) for r in json.loads(raw))


class DbShared:
    def __init__(self, dsn: str, *, actor: str, outbox: Outbox | None = None) -> None:
        self.dsn, self.actor = dsn, actor
        self.outbox = outbox or Outbox(dsn)

    async def _noted(self, con: asyncpg.Connection, person: str, note: Note | None) -> None:
        """The log line and the audit row of `note`, in the open transaction of `con`."""
        if note is None:
            return
        await self.outbox.append(con, note.event)
        await con.execute(
            "INSERT INTO assist.memory_log (person, at, operation, entry, count, role,"
            " operation_id, correlation_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
            person,
            _ts(note.at),
            note.operation,
            note.entry,
            note.count,
            note.role or None,
            note.operation_id,
            note.correlation_id,
        )

    async def _con(self) -> asyncpg.Connection:
        return await asyncpg.connect(self.dsn)

    async def settings(self, person: str) -> dict[str, Any] | None:
        con = await self._con()
        try:
            raw = await con.fetchval(
                "SELECT body FROM assist.person_settings WHERE person = $1", person
            )
        finally:
            await con.close()
        return None if raw is None else dict(json.loads(raw))

    async def save_settings(self, person: str, body: dict[str, Any]) -> None:
        con = await self._con()
        try:
            await con.execute(
                "INSERT INTO assist.person_settings (person, body) VALUES ($1, $2::jsonb)"
                " ON CONFLICT (person) DO UPDATE SET body = excluded.body, updated_at = now()",
                person,
                json.dumps(body),
            )
        finally:
            await con.close()

    async def record(self, person: str, kind: str, facts: dict[str, str]) -> None:
        if kind not in (READ, ACTION):
            raise ValueError(kind)
        con = await self._con()
        try:
            await con.execute(
                "SELECT assist.gov_append($1, $2, $3, $4::jsonb)",
                kind,
                person,
                self.actor,
                json.dumps(facts),
            )
        finally:
            await con.close()

    async def _journal(self, person: str, kind: str) -> list[asyncpg.Record]:
        con = await self._con()
        try:
            return list(
                await con.fetch(
                    "SELECT seq, detail FROM assist.governance"
                    " WHERE object = $1 AND action = $2 ORDER BY seq",
                    person,
                    kind,
                )
            )
        finally:
            await con.close()

    async def reads(self, person: str) -> list[dict[str, Any]]:
        days: dict[str, set[str]] = {}
        for r in await self._journal(person, READ):
            d = json.loads(r["detail"])
            days.setdefault(str(d["day"]), set()).add(str(d["source"]))
        return [{"day": k, "sources": sorted(v)} for k, v in sorted(days.items())]

    async def actions(self, person: str) -> list[dict[str, str]]:
        out = []
        for r in await self._journal(person, ACTION):
            d = json.loads(r["detail"])
            out.append({"seq": str(r["seq"]), **{k: str(v) for k, v in d.items()}})
        return out

    async def memory(self, person: str) -> list[tuple[int, MemoryEntry]]:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                rows = await con.fetch(
                    "SELECT * FROM assist.memory_entries WHERE expires_at > now() ORDER BY id"
                )
        finally:
            await con.close()
        return [
            (
                int(r["id"]),
                MemoryEntry(
                    owner=r["owner"],
                    content=r["content"],
                    kind=r["kind"],
                    origin_room=r["origin_room"],
                    origin_message=r["origin_msg"],
                    origin_at=_epoch(r["origin_at"]) or 0,
                    label=r["label"],
                    confirmed=r["confirmed"],
                    expires_at=_epoch(r["expires_at"]),
                    derived=r["derived"],
                    label_room=r["label_room"],
                    source_refs=_refs(r["source_refs"]),
                    data_class=DataClass(r["data_class"]),
                    purpose=r["purpose"],
                    created_at=_epoch(r["created_at"]) or 0,
                    state=r["state"],
                ),
            )
            for r in rows
        ]

    async def remember(self, entry: MemoryEntry, note: Note | None = None) -> int:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", entry.owner)
                eid = await con.fetchval(
                    "INSERT INTO assist.memory_entries (owner, content, kind, origin_room,"
                    " origin_msg, origin_at, label, confirmed, derived, expires_at, label_room,"
                    " source_refs, data_class, purpose, created_at, state)"
                    " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9,"
                    " coalesce($10, now() + interval '1095 days'), $11, $12::jsonb, $13, $14,"
                    " $15, $16) RETURNING id",
                    entry.owner,
                    entry.content,
                    entry.kind,
                    entry.origin_room,
                    entry.origin_message,
                    _ts(entry.origin_at),
                    entry.label,
                    entry.confirmed,
                    entry.derived,
                    _ts(entry.expires_at),
                    entry.label_room,
                    json.dumps([r.as_json() for r in entry.source_refs]),
                    int(entry.data_class),
                    entry.purpose,
                    _ts(entry.created_at),
                    entry.state,
                )
                if note is not None:
                    await self._noted(con, entry.owner, note.completed(entry=str(eid)))
        finally:
            await con.close()
        return int(eid)

    async def note(self, entry: MemoryEntry, written: Note | None = None) -> int:
        """An entry by hand through `assist.memory_note`: assist-api cannot write the table.

        `written` is its log line and audit row, in the same transaction (ADR 0051).
        """
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", entry.owner)
                eid = await con.fetchval(
                    "SELECT assist.memory_note($1, $2, $3, $4)",
                    entry.content,
                    entry.kind,
                    entry.origin_room,
                    _ts(entry.expires_at),
                )
                if written is not None:
                    await self._noted(con, entry.owner, written.completed(entry=str(eid)))
        finally:
            await con.close()
        return int(eid)

    async def forget(self, person: str, entry_id: int, note: Note | None = None) -> None:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                if not await con.fetchval("SELECT assist.memory_forget($1)", entry_id):
                    raise KeyError(entry_id)
                await self._noted(con, person, note)
        finally:
            await con.close()

    async def forget_all(self, person: str, note: Note | None = None) -> int:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                n = int(await con.fetchval("SELECT assist.memory_forget_all()"))
                await self._noted(con, person, note and note.completed(count=n))
        finally:
            await con.close()
        return n

    async def correct(
        self, person: str, entry_id: int, expected: str, content: str, note: Note | None = None
    ) -> bool:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                done = bool(
                    await con.fetchval(
                        "SELECT assist.memory_correct($1, $2, $3)", entry_id, expected, content
                    )
                )
                if done:
                    await self._noted(con, person, note)
        finally:
            await con.close()
        return done

    async def log_memory(self, person: str, notes: list[Note]) -> None:
        if not notes:
            return
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                for note in notes:
                    await self._noted(con, person, note)
        finally:
            await con.close()

    async def memory_refused(self, person: str, note: Note) -> None:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                await self.outbox.append(con, note.event)
                await con.execute(
                    "SELECT assist.memory_refused($1, $2, $3, $4)",
                    note.entry,
                    note.role,
                    note.operation_id,
                    note.correlation_id,
                )
        finally:
            await con.close()

    async def memory_log(self, person: str, *, limit: int = LOG_MAX) -> list[LogLine]:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                rows = await con.fetch(
                    "SELECT at, operation, entry, count, role, operation_id, correlation_id"
                    " FROM assist.memory_log ORDER BY id DESC LIMIT $1",
                    max(1, min(limit, LOG_MAX)),
                )
        finally:
            await con.close()
        return [
            LogLine(
                r["at"].timestamp(),
                r["operation"],
                r["entry"],
                int(r["count"]),
                r["role"],
                r["operation_id"],
                r["correlation_id"],
            )
            for r in rows
        ]

    async def journal(self, person: str, action: str, facts: dict[str, str]) -> None:
        if action not in ME_ACTIONS:
            raise ValueError(action)
        con = await self._con()
        try:
            await con.execute(
                "SELECT assist.gov_append($1, $2, $3, $4::jsonb)",
                action,
                person,
                self.actor,
                json.dumps(facts),
            )
        finally:
            await con.close()

    async def mark_sources(self, person: str, room: str, refs: tuple[SourceRef, ...]) -> None:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                await con.execute(
                    "INSERT INTO assist.memory_source_marks (person, room, refs)"
                    " VALUES ($1, $2, $3::jsonb)",
                    person,
                    room,
                    json.dumps([r.as_json() for r in refs]),
                )
                await con.execute(
                    "DELETE FROM assist.memory_source_marks WHERE person = $1 AND room = $2"
                    " AND id NOT IN (SELECT id FROM assist.memory_source_marks"
                    " WHERE person = $1 AND room = $2 ORDER BY id DESC LIMIT $3)",
                    person,
                    room,
                    MARKS_KEPT,
                )
        finally:
            await con.close()

    async def recent_sources(self, person: str, room: str, *, turns: int) -> list[SourceRef]:
        if turns <= 0:
            return []
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                rows = await con.fetch(
                    "SELECT refs FROM assist.memory_source_marks WHERE person = $1 AND room = $2"
                    " ORDER BY id DESC LIMIT $3",
                    person,
                    room,
                    turns,
                )
        finally:
            await con.close()
        refs = [ref for r in reversed(rows) for ref in _refs(r["refs"])]
        return list(dict.fromkeys(refs))

    async def clear_sources(self, person: str, room: str) -> None:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                await con.execute(
                    "DELETE FROM assist.memory_source_marks WHERE person = $1 AND room = $2",
                    person,
                    room,
                )
        finally:
            await con.close()

    async def block_memory(self, person: str, entry_id: int) -> bool:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                done = await con.fetchval("SELECT assist.memory_block($1)", entry_id)
        finally:
            await con.close()
        return bool(done)

    async def expire_memory(self, person: str, *, now: float, max_days: int) -> int:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                n = await con.fetchval("SELECT assist.memory_expire($1, $2)", _ts(now), max_days)
        finally:
            await con.close()
        return int(n)

    async def deactivated(self, person: str) -> int | None:
        con = await self._con()
        try:
            at = await con.fetchval(
                "SELECT deactivated_at FROM assist.person_leavers WHERE person = $1", person
            )
        finally:
            await con.close()
        return _epoch(at)

    async def erase_person(
        self, person: str, *, now: float, after_days: int
    ) -> dict[str, int] | None:
        con = await self._con()
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                raw = await con.fetchval("SELECT assist.person_erase($1, $2)", _ts(now), after_days)
        finally:
            await con.close()
        if raw is None:
            return None
        return {str(k): int(v) for k, v in json.loads(raw).items()}
