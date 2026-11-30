"""Revocation of standing grants over assist-db (SE-03, NF-07).

The person revokes on the transparency page (role of assist-api). The gate
checks before every use; it refreshes its cache at most every `refresh_s`
seconds, so a revocation is effective within that interval plus one query,
far below the 300 seconds of NF-07.
"""

from __future__ import annotations

import json
import time

import asyncpg


class DbRevocations:
    def __init__(self, con: asyncpg.Connection, *, refresh_s: float = 5.0) -> None:
        self.con = con
        self.refresh_s = refresh_s
        self._cache: frozenset[str] = frozenset()
        self._loaded = -float("inf")

    async def grants_of(self, person: str) -> list[asyncpg.Record]:
        return list(
            await self.con.fetch(
                "SELECT g.grant_id, g.target FROM assist.sealed_grants g"
                " WHERE g.person = $1 AND NOT EXISTS (SELECT 1 FROM assist.grant_revocations r"
                " WHERE r.grant_id = g.grant_id) ORDER BY g.grant_id",
                person,
            )
        )

    async def revoke(self, grant_id: str, *, by: str) -> None:
        async with self.con.transaction():
            row = await self.con.fetchrow(
                "SELECT person, target FROM assist.sealed_grants WHERE grant_id = $1", grant_id
            )
            if row is None or row["person"] != by:
                raise PermissionError("only the person revokes their grant")
            await self.con.execute(
                "INSERT INTO assist.grant_revocations (grant_id, person, revoked_by)"
                " VALUES ($1, $2, $3) ON CONFLICT (grant_id) DO NOTHING",
                grant_id,
                row["person"],
                by,
            )
            await self.con.execute(
                "SELECT assist.gov_append('grant.revoked', $1, $2, $3::jsonb)",
                row["person"],
                by,
                json.dumps({"grant": grant_id, "target": row["target"]}),
            )
        self._loaded = -float("inf")

    async def _refresh(self) -> None:
        if time.monotonic() - self._loaded < self.refresh_s:
            return
        rows = await self.con.fetch("SELECT grant_id FROM assist.grant_revocations")
        self._cache = frozenset(r["grant_id"] for r in rows)
        self._loaded = time.monotonic()

    async def is_revoked(self, grant_id: str) -> bool:
        await self._refresh()
        return grant_id in self._cache

    async def purge(self) -> int:
        """Gate: remove the sealed rows of revoked grants."""
        await self._refresh()
        if not self._cache:
            return 0
        result = await self.con.execute(
            "DELETE FROM assist.sealed_grants WHERE grant_id = ANY($1::text[])", list(self._cache)
        )
        return int(str(result).rsplit(" ", 1)[-1])
