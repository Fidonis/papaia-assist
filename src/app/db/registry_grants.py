"""Sealed registry grants of assist-gate in assist-db (ADR 0027).

Rows live in `assist.sealed_grants` (only the gate's role writes them). A
revocation by the person on the transparency page (assist-api) counts at
once: `get` never returns a revoked grant. A new grant replaces the old row
in the same transaction and enters the governance chain.
"""

from __future__ import annotations

import json

import asyncpg

from app.auth.sealed import SealedRow


class DbGrantStore:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    @classmethod
    async def connect(cls, dsn: str) -> DbGrantStore:
        return cls(await asyncpg.create_pool(dsn, min_size=1, max_size=4))

    async def put(
        self,
        person: str,
        target: str,
        grant_id: str,
        row: SealedRow,
        expires: float | None = None,
    ) -> str | None:
        async with self.pool.acquire() as con, con.transaction():
            old = await con.fetchval(
                "SELECT grant_id FROM assist.sealed_grants WHERE person = $1 AND target = $2",
                person,
                target,
            )
            await con.execute(
                "DELETE FROM assist.sealed_grants WHERE person = $1 AND target = $2",
                person,
                target,
            )
            await con.execute(
                "INSERT INTO assist.sealed_grants (grant_id, person, target, ciphertext, nonce,"
                " wrapped_key, key_nonce, key_version, expires_at)"
                " VALUES ($1,$2,$3,$4,$5,$6,$7,$8,to_timestamp($9))",
                grant_id,
                person,
                target,
                row.ciphertext,
                row.nonce,
                row.wrapped_key,
                row.key_nonce,
                row.key_version,
                expires,
            )
            await con.execute(
                "SELECT assist.gov_append('grant.created', $1, $2, $3::jsonb)",
                person,
                person,
                json.dumps({"grant": grant_id, "target": target}),
            )
            return None if old is None else str(old)

    async def delete(self, person: str, target: str) -> str | None:
        async with self.pool.acquire() as con, con.transaction():
            gid = await con.fetchval(
                "DELETE FROM assist.sealed_grants WHERE person = $1 AND target = $2"
                " RETURNING grant_id",
                person,
                target,
            )
            if gid is not None:
                await con.execute(
                    "SELECT assist.gov_append('grant.revoked', $1, $2, $3::jsonb)",
                    person,
                    person,
                    json.dumps({"grant": gid, "target": target}),
                )
            return None if gid is None else str(gid)

    async def get(self, person: str, target: str) -> tuple[str, SealedRow] | None:
        r = await self.pool.fetchrow(
            "SELECT * FROM assist.sealed_grants g WHERE person = $1 AND target = $2"
            " AND (expires_at IS NULL OR expires_at > now())"
            " AND NOT EXISTS (SELECT 1 FROM assist.grant_revocations v"
            " WHERE v.grant_id = g.grant_id)",
            person,
            target,
        )
        if r is None:
            return None
        return str(r["grant_id"]), SealedRow(
            ciphertext=bytes(r["ciphertext"]),
            nonce=bytes(r["nonce"]),
            wrapped_key=bytes(r["wrapped_key"]),
            key_nonce=bytes(r["key_nonce"]),
            key_version=int(r["key_version"]),
        )


class LazyGrantStore:
    """Connects on first use: the service starts before its database answers."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._store: DbGrantStore | None = None

    async def _db(self) -> DbGrantStore:
        if self._store is None:
            self._store = await DbGrantStore.connect(self.dsn)
        return self._store

    async def put(
        self,
        person: str,
        target: str,
        grant_id: str,
        row: SealedRow,
        expires: float | None = None,
    ) -> str | None:
        return await (await self._db()).put(person, target, grant_id, row, expires)

    async def get(self, person: str, target: str) -> tuple[str, SealedRow] | None:
        return await (await self._db()).get(person, target)

    async def delete(self, person: str, target: str) -> str | None:
        return await (await self._db()).delete(person, target)
