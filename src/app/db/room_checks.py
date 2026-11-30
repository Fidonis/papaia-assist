"""The tally of rights checks per room and minute in assist-db (ASS-22-A11).

Belongs to assist-gate. Every worker of the gate counts in the one table
`assist.room_checks`; the transaction holds an advisory lock on the room, so
reading the count and adding a question's calls is one step for all workers.
The rows hold the room key, a time and a count, nothing of a person.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg


class _Tally:
    def __init__(self, con: asyncpg.Connection) -> None:
        self.con = con

    async def used(self, room: str, since: float) -> int:
        # Rows older than the minute count for no room any more.
        await self.con.execute("DELETE FROM assist.room_checks WHERE at < $1", since)
        found = await self.con.fetchval(
            "SELECT coalesce(sum(calls), 0) FROM assist.room_checks WHERE room = $1", room
        )
        return int(found)

    async def add(self, room: str, at: float, calls: int) -> None:
        await self.con.execute(
            "INSERT INTO assist.room_checks (room, at, calls) VALUES ($1, $2, $3)", room, at, calls
        )


class DbRoomChecks:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    @asynccontextmanager
    async def locked(self, room: str) -> AsyncIterator[_Tally]:
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute(
                    "SELECT pg_advisory_xact_lock(hashtext('room_checks:' || $1))", room
                )
                yield _Tally(con)
        finally:
            await con.close()
