"""Emergency stops in assist-db (FA-73, NF-06).

`assist-api` sets and lifts stops; `assist-gate` and `assist-core` only read.
The reader keeps a cache and refreshes it at most every `refresh_s` seconds,
so a stop is effective within that interval plus one query, far below the
10 seconds of NF-06.
"""

from __future__ import annotations

import json
import time

import asyncpg

from app.core.stops import SCOPES, StopTarget, wanted


class DbStopRegistry:
    def __init__(self, con: asyncpg.Connection, *, refresh_s: float = 2.0) -> None:
        self.con = con
        self.refresh_s = refresh_s
        self._cache: frozenset[tuple[str, str]] = frozenset()
        self._loaded = -float("inf")

    async def set(self, scope: str, value: str, *, by: str) -> None:
        if scope not in SCOPES:
            raise ValueError(f"unknown stop scope {scope}")
        async with self.con.transaction():
            await self.con.execute(
                "INSERT INTO assist.stops (scope, value, set_by) VALUES ($1, $2, $3)"
                " ON CONFLICT (scope, value) DO NOTHING",
                scope,
                value,
                by,
            )
            await self.con.execute(
                "SELECT assist.gov_append('stop.set', $1, $2, $3::jsonb)",
                scope,
                by,
                json.dumps({"value": value}),
            )
        self._loaded = -float("inf")

    async def lift(self, scope: str, value: str, *, by: str) -> None:
        async with self.con.transaction():
            await self.con.execute(
                "DELETE FROM assist.stops WHERE scope = $1 AND value = $2", scope, value
            )
            await self.con.execute(
                "SELECT assist.gov_append('stop.lifted', $1, $2, $3::jsonb)",
                scope,
                by,
                json.dumps({"value": value}),
            )
        self._loaded = -float("inf")

    async def _refresh(self) -> None:
        if time.monotonic() - self._loaded < self.refresh_s:
            return
        rows = await self.con.fetch("SELECT scope, value FROM assist.stops")
        self._cache = frozenset((r["scope"], r["value"]) for r in rows)
        self._loaded = time.monotonic()

    async def active_for(self, t: StopTarget) -> frozenset[str]:
        await self._refresh()
        hold = wanted(t)
        return frozenset(s for s, v in self._cache if (s, v) in hold)

    async def active(self) -> frozenset[tuple[str, str]]:
        """Every stop in force now, read afresh (for the list and the lift)."""
        self._loaded = -float("inf")
        await self._refresh()
        return self._cache


class LazyStopStore:
    """The writer side of assist-api: one connection, made on first use and anew when lost."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._registry: DbStopRegistry | None = None

    async def _reg(self) -> DbStopRegistry:
        if self._registry is None:
            self._registry = DbStopRegistry(await asyncpg.connect(self.dsn), refresh_s=0.0)
        return self._registry

    async def set(self, scope: str, value: str, *, by: str) -> None:
        try:
            await (await self._reg()).set(scope, value, by=by)
        except Exception:
            self._registry = None
            raise

    async def lift(self, scope: str, value: str, *, by: str) -> None:
        try:
            await (await self._reg()).lift(scope, value, by=by)
        except Exception:
            self._registry = None
            raise

    async def active(self) -> frozenset[tuple[str, str]]:
        try:
            return await (await self._reg()).active()
        except Exception:
            self._registry = None
            raise
