"""Group rooms in assist-db (migrations 0030 and 0033, ADR 0054, 0057).

Every statement runs in a transaction that names the acting person first: the
row rule of migration 0030 then shows and writes rows of a room only while the
person is a member (ASS-21-A3). The room lock is `SELECT … FOR UPDATE` on the
room's row; member changes and the release of an answer take it, so an answer
is kept only for the members it was computed for (ASS-23-A1). A note on
withheld content and a read mark are the person's own rows (migration 0033).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import asyncpg

from app.core.group_rooms import Ask, Line, Member, Room, Stamp

_LINES = (
    "SELECT seq, room, sender, author, body, extract(epoch FROM at)::bigint AS at,"
    " audience, asked_by FROM assist.room_messages WHERE room = $1 AND seq > $2 ORDER BY seq"
)


def _ts(at: int) -> datetime:
    return datetime.fromtimestamp(at, UTC)


def _line(r: asyncpg.Record) -> Line:
    raw = r["audience"]
    stamp = Stamp.from_json(json.loads(raw)) if raw is not None else None
    return Line(
        int(r["seq"]),
        r["room"],
        r["sender"],
        r["author"],
        r["body"],
        int(r["at"]),
        stamp,
        r["asked_by"],
    )


def _ask(r: asyncpg.Record) -> Ask:
    return Ask(
        r["id"],
        r["room"],
        r["person"],
        int(r["line"]),
        frozenset(r["members"]),
        int(r["round"]),
        int(r["at"]),
        bool(r["answered"]),
    )


async def _members(con: asyncpg.Connection, room_id: str) -> tuple[Member, ...]:
    rows = await con.fetch(
        "SELECT person, name, manager, extract(epoch FROM joined_at)::bigint AS joined_at"
        " FROM assist.room_members WHERE room = $1 ORDER BY joined_at, person",
        room_id,
    )
    return tuple(Member(r["person"], r["name"], r["manager"], int(r["joined_at"])) for r in rows)


_ROOM = (
    "SELECT id, name, owner, extract(epoch FROM created_at)::bigint AS created_at"
    " FROM assist.rooms WHERE id = $1"
)
_ROOM_LOCKED = _ROOM + " FOR UPDATE"


async def _room(con: asyncpg.Connection, room_id: str, *, lock: bool = False) -> Room | None:
    row = await con.fetchrow(_ROOM_LOCKED if lock else _ROOM, room_id)
    if row is None:
        return None
    return Room(
        row["id"],
        row["name"],
        row["owner"],
        int(row["created_at"]),
        await _members(con, room_id),
    )


class _DbLocked:
    """The room's row is locked for the transaction of `actor`."""

    def __init__(self, con: asyncpg.Connection, room: Room, actor: str) -> None:
        self.con, self.room, self.actor = con, room, actor

    @property
    def members(self) -> frozenset[str]:
        return self.room.member_ids

    async def set_members(self, members: tuple[Member, ...]) -> None:
        rid, keep = self.room.id, {m.person for m in members}
        if not members:
            # Deleted while the actor is still a member; lines and members go with it.
            await self.con.execute("DELETE FROM assist.rooms WHERE id = $1", rid)
            return
        for m in members:
            if m.person not in self.room.member_ids:
                await self.con.execute(
                    "INSERT INTO assist.room_members (room, person, name, manager, joined_at)"
                    " VALUES ($1, $2, $3, $4, $5)",
                    rid,
                    m.person,
                    m.name,
                    m.manager,
                    _ts(m.joined_at),
                )
        # Others first: a member who leaves sees nothing of the room after her own row.
        gone = sorted(self.room.member_ids - keep, key=lambda p: (p == self.actor, p))
        for person in gone:
            await self.con.execute(
                "DELETE FROM assist.room_members WHERE room = $1 AND person = $2", rid, person
            )

    async def asks(self) -> list[Ask]:
        rows = await self.con.fetch(
            "SELECT id, room, person, line, members, round, answered,"
            " extract(epoch FROM at)::bigint AS at FROM assist.room_asks WHERE room = $1",
            self.room.id,
        )
        return [_ask(r) for r in rows]

    async def answer(self, text: str, key: str, stamp: Stamp, asked_by: str) -> Line | None:
        row = await self.con.fetchrow(
            "INSERT INTO assist.room_messages"
            " (room, sender, author, body, key, audience, asked_by, at)"
            " VALUES ($1, 'assistant', $2, $3, $4, $5::jsonb, $2, $6)"
            " ON CONFLICT (key) DO NOTHING"
            " RETURNING seq, room, sender, author, body,"
            " extract(epoch FROM at)::bigint AS at, audience, asked_by",
            self.room.id,
            asked_by,
            text,
            key,
            json.dumps(stamp.to_json()),
            _ts(stamp.computed_at),
        )
        return None if row is None else _line(row)

    async def again(self, ask: Ask, members: frozenset[str], at: int) -> Ask:
        new = Ask(ask.id, ask.room, ask.asker, ask.line, members, ask.round + 1, at)
        await self.con.execute(
            "UPDATE assist.room_asks"
            " SET members = $2, round = $3, keys = $4, at = $5, answered = false WHERE id = $1",
            ask.id,
            sorted(members),
            new.round,
            new.delivery_keys(),
            _ts(at),
        )
        return new

    async def answered(self, ask: Ask) -> None:
        await self.con.execute("UPDATE assist.room_asks SET answered = true WHERE id = $1", ask.id)

    async def drop(self, ask: Ask) -> None:
        await self.con.execute("DELETE FROM assist.room_asks WHERE id = $1", ask.id)

    async def notice(self, ask: Ask, at: int) -> Line | None:
        row = await self.con.fetchrow(
            "SELECT seq, room, sender, author, body, extract(epoch FROM at)::bigint AS at,"
            " audience, asked_by FROM assist.room_messages WHERE room = $1 AND key = $2",
            self.room.id,
            ask.key("answer"),
        )
        if row is None:
            return None
        await self.con.execute(
            "INSERT INTO assist.room_notices (room, line, question, person, at)"
            " VALUES ($1, $2, $3, $4, $5) ON CONFLICT (line, person) DO NOTHING",
            self.room.id,
            row["seq"],
            ask.line,
            ask.asker,
            _ts(at),
        )
        return _line(row)

    async def question(self, ask: Ask) -> str:
        body = await self.con.fetchval(
            "SELECT body FROM assist.room_messages WHERE room = $1 AND seq = $2",
            ask.room,
            ask.line,
        )
        return str(body or "")


class DbRoomStore:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    @asynccontextmanager
    async def _as(self, person: str) -> AsyncIterator[asyncpg.Connection]:
        """A connection in a transaction of `person` (row rule, AR-10)."""
        if not person:
            raise ValueError("a room is always used by a person")
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                yield con
        finally:
            await con.close()

    async def create(self, room: Room) -> None:
        [creator] = room.members
        async with self._as(room.created_by) as con:
            # No RETURNING: the row is visible to the creator only once she is a member.
            await con.execute(
                "INSERT INTO assist.rooms (id, name, owner, created_at) VALUES ($1, $2, $3, $4)",
                room.id,
                room.name,
                room.created_by,
                _ts(room.created_at),
            )
            await con.execute(
                "INSERT INTO assist.room_members (room, person, name, manager, joined_at)"
                " VALUES ($1, $2, $3, true, $4)",
                room.id,
                creator.person,
                creator.name,
                _ts(creator.joined_at),
            )

    async def room(self, room_id: str, viewer: str) -> Room | None:
        async with self._as(viewer) as con:
            return await _room(con, room_id)

    async def rooms_of(self, person: str) -> list[Room]:
        async with self._as(person) as con:
            ids = await con.fetch(
                "SELECT r.id FROM assist.rooms r JOIN assist.room_members m ON m.room = r.id"
                " WHERE m.person = $1 ORDER BY r.created_at, r.id",
                person,
            )
            return [r for i in ids if (r := await _room(con, i["id"])) is not None]

    async def add_line(
        self, room_id: str, author: str, text: str, key: str, at: int
    ) -> Line | None:
        async with self._as(author) as con:
            row = await con.fetchrow(
                "INSERT INTO assist.room_messages (room, sender, author, body, key, at)"
                " VALUES ($1, 'person', $2, $3, $4, $5) ON CONFLICT (key) DO NOTHING"
                " RETURNING seq, room, sender, author, body,"
                " extract(epoch FROM at)::bigint AS at, audience, asked_by",
                room_id,
                author,
                text,
                key,
                _ts(at),
            )
        return None if row is None else _line(row)

    async def lines(self, room_id: str, viewer: str, *, after: int = 0) -> list[Line]:
        async with self._as(viewer) as con:
            return [_line(r) for r in await con.fetch(_LINES, room_id, after)]

    async def add_ask(self, ask: Ask) -> None:
        async with self._as(ask.asker) as con:
            await con.execute(
                "INSERT INTO assist.room_asks (id, room, person, line, members, round, keys, at)"
                " VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
                ask.id,
                ask.room,
                ask.asker,
                ask.line,
                sorted(ask.members),
                ask.round,
                ask.delivery_keys(),
                _ts(ask.at),
            )

    async def asker_of(self, room_id: str, key: str) -> str | None:
        con = await asyncpg.connect(self.dsn)
        try:
            found: Any = await con.fetchval("SELECT assist.room_asker($1, $2)", room_id, key)
        finally:
            await con.close()
        return None if found is None else str(found)

    @asynccontextmanager
    async def locked(self, room_id: str, actor: str) -> AsyncIterator[_DbLocked | None]:
        async with self._as(actor) as con:
            room = await _room(con, room_id, lock=True)
            yield None if room is None else _DbLocked(con, room, actor)

    async def purge(self, before: int) -> int:
        con = await asyncpg.connect(self.dsn)
        try:
            return int(await con.fetchval("SELECT assist.room_purge($1)", _ts(before)))
        finally:
            await con.close()

    async def notices(self, room_id: str, viewer: str) -> dict[int, int]:
        async with self._as(viewer) as con:
            rows = await con.fetch(
                "SELECT line, question FROM assist.room_notices WHERE room = $1 AND person = $2",
                room_id,
                viewer,
            )
        return {int(r["line"]): int(r["question"]) for r in rows}

    async def read(self, room_id: str, person: str) -> tuple[int, int] | None:
        async with self._as(person) as con:
            row = await con.fetchrow(
                "SELECT since, seen FROM assist.room_reads WHERE room = $1 AND person = $2",
                room_id,
                person,
            )
        return None if row is None else (int(row["since"]), int(row["seen"]))

    async def set_read(self, room_id: str, person: str, since: int, seen: int) -> None:
        async with self._as(person) as con:
            await con.execute(
                "INSERT INTO assist.room_reads (room, person, since, seen) VALUES ($1, $2, $3, $4)"
                " ON CONFLICT (room, person) DO UPDATE SET since = $3, seen = $4",
                room_id,
                person,
                since,
                seen,
            )
