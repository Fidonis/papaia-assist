"""The lock of one person's grants across all processes of assist-gate (ADR 0039).

A lock of the database session. It ends with the connection, so a process that dies
holds nobody up. Everything under the lock runs on the connection that holds it: a
second one from the pool could wait for a task that waits for the lock.

A renewal holds its connection while the identity provider answers. Renewals
therefore have a pool of their own: with a provider that hangs, other persons still
see, give and withdraw their grants.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress

import asyncpg

from app.auth.renewal import WAIT_S, GrantMissingError, Locks


class Pools:
    """The connections of one store: one pool for renewals, one for everything else."""

    def __init__(self, dsn: str, *, size: int = 4) -> None:
        self.dsn, self.size = dsn, size
        self._pools: dict[bool, asyncpg.Pool] = {}
        self._opening = asyncio.Lock()
        self._locks = Locks()

    async def pool(self, *, renewal: bool = False) -> asyncpg.Pool:
        """Opened with its first use: the gate starts before its database answers."""
        async with self._opening:
            if renewal not in self._pools:
                self._pools[renewal] = await asyncpg.create_pool(
                    self.dsn, min_size=1, max_size=self.size
                )
            return self._pools[renewal]

    @asynccontextmanager
    async def locked(self, key: str, *, renewal: bool) -> AsyncIterator[asyncpg.Connection]:
        """A connection that holds the lock `key`; tasks of this process wait without one.

        Who waits longer than `WAIT_S` for the lock and a connection together is told to
        try later (`ASSIST-GRANT-IDP`); the grant stays as it is.
        """
        async with AsyncExitStack() as held:
            try:
                async with asyncio.timeout(WAIT_S):
                    await held.enter_async_context(self._locks.held(key))
                    pool = await self.pool(renewal=renewal)
                    con = await held.enter_async_context(pool.acquire())
                    await con.execute("SELECT pg_advisory_lock(hashtextextended($1, 0))", key)
            except TimeoutError:
                raise GrantMissingError("the grant is in use", "ASSIST-GRANT-IDP") from None
            try:
                yield con
            finally:
                # A lost connection has given the lock back already.
                with suppress(asyncpg.PostgresError, asyncpg.InterfaceError, OSError):
                    await con.execute("SELECT pg_advisory_unlock(hashtextextended($1, 0))", key)

    async def close(self) -> None:
        for pool in self._pools.values():
            await pool.close()
        self._pools.clear()
