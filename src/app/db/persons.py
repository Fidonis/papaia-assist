"""The register of persons in assist-db (ASS-03, migration 0036).

Every statement runs in a transaction that names the person first: the row
rule of migration 0036 then shows and adds only that person's row. Only
assist-api reads and writes the register.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg

from app.core.persons import checked


class DbPersons:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    @asynccontextmanager
    async def _as(self, person: str) -> AsyncIterator[asyncpg.Connection]:
        """A connection in a transaction of `person` alone (row rule, AR-10)."""
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute(
                    "SELECT set_config('assist.principal', $1, true)", checked(person)
                )
                yield con
        finally:
            await con.close()

    async def register(self, person: str) -> bool:
        async with self._as(person) as con:
            first = await con.fetchval(
                "INSERT INTO assist.persons (person) VALUES ($1)"
                " ON CONFLICT (person) DO NOTHING RETURNING 1",
                person,
            )
        return first is not None

    async def known(self, person: str) -> bool:
        async with self._as(person) as con:
            found = await con.fetchval("SELECT 1 FROM assist.persons WHERE person = $1", person)
        return found is not None
