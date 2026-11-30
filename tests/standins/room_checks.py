"""Stand-in of the shared tally of rights checks per room (ASS-22-A11).

It plays the part of the table `assist.room_checks` in assist-db: one store
that several workers of the gate share, with one lock per room held for the
whole read and write, as the advisory lock of the database holds it. The
values are synthetic.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class SharedTallies:
    """Rows of (room, time, calls), shared by every limiter built on it."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, float, int]] = []
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.opened = 0

    @asynccontextmanager
    async def locked(self, room: str) -> AsyncIterator[SharedTallies]:
        self.opened += 1
        async with self._locks[room]:
            # Let another worker run while this one holds the room: it has to wait.
            await asyncio.sleep(0)
            yield self

    async def used(self, room: str, since: float) -> int:
        self.rows = [r for r in self.rows if r[1] >= since]
        return sum(calls for r, _, calls in self.rows if r == room)

    async def add(self, room: str, at: float, calls: int) -> None:
        self.rows.append((room, at, calls))
