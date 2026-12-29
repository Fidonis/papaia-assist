"""Sealed registry grants of assist-gate in assist-db (ADR 0027).

Rows live in `assist.sealed_grants` (only the gate's role writes them). A
revocation by the person on the transparency page (assist-api) counts at
once: `get` never returns a revoked grant. A new grant replaces the old row
in the same transaction and enters the governance chain. Every change runs under
the lock of the person (`grant_lock`), which all processes share (ADR 0039).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.auth.sealed import SealedRow
from app.db.grant_rows import PersonRows, PersonStore, sealed_row


class GrantRows(PersonRows):
    """The rows on one connection (or the pool, to read only)."""

    async def put(
        self,
        person: str,
        target: str,
        grant_id: str,
        row: SealedRow,
        expires: float | None = None,
    ) -> str | None:
        async with self.con.transaction():
            old = await self.con.fetchval(
                "SELECT grant_id FROM assist.sealed_grants WHERE person = $1 AND target = $2",
                person,
                target,
            )
            await self.con.execute(
                "DELETE FROM assist.sealed_grants WHERE person = $1 AND target = $2",
                person,
                target,
            )
            await self.con.execute(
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
            await self.con.execute(
                "SELECT assist.gov_append('grant.created', $1, $2, $3::jsonb)",
                person,
                person,
                json.dumps({"grant": grant_id, "target": target}),
            )
            return None if old is None else str(old)

    async def get(self, person: str, target: str) -> tuple[str, SealedRow] | None:
        r = await self.con.fetchrow(
            "SELECT * FROM assist.sealed_grants g WHERE person = $1 AND target = $2"
            " AND (expires_at IS NULL OR expires_at > now())"
            " AND NOT EXISTS (SELECT 1 FROM assist.grant_revocations v"
            " WHERE v.grant_id = g.grant_id)",
            person,
            target,
        )
        if r is None:
            return None
        return str(r["grant_id"]), sealed_row(r)

    async def ever(self, person: str, target: str) -> bool:
        """Whether the person ever gave this grant: one is kept, or the end of one is."""
        return bool(
            await self.con.fetchval(
                "SELECT EXISTS (SELECT 1 FROM assist.sealed_grants WHERE person = $1"
                " AND target = $2) OR EXISTS (SELECT 1 FROM assist.grant_revocations"
                " WHERE person = $1)",
                person,
                target,
            )
        )

    async def renewed(self, grant_id: str, row: SealedRow) -> bool:
        """The next token in the place of this one; False: the grant is gone.

        The end of the grant stays: the gate's role cannot change `expires_at`.
        """
        found = await self.con.fetchval(
            "UPDATE assist.sealed_grants SET ciphertext = $2, nonce = $3, wrapped_key = $4,"
            " key_nonce = $5, key_version = $6 WHERE grant_id = $1 RETURNING 1",
            grant_id,
            row.ciphertext,
            row.nonce,
            row.wrapped_key,
            row.key_nonce,
            row.key_version,
        )
        return found is not None


class DbGrantStore(PersonStore):
    async def get(self, person: str, target: str) -> tuple[str, SealedRow] | None:
        return await GrantRows(await self.pools.pool()).get(person, target)

    async def ever(self, person: str, target: str) -> bool:
        return await GrantRows(await self.pools.pool()).ever(person, target)

    @asynccontextmanager
    async def locked(self, person: str, *, renewal: bool = False) -> AsyncIterator[GrantRows]:
        async with self._held(person, renewal=renewal) as con:
            yield GrantRows(con)
