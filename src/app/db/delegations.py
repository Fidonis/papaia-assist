"""Delegations of assist-gate in assist-db, table `assist.delegations` (ADR 0039).

Only the gate's role reads and writes the table. A replaced or revoked row
keeps its id, times and purposes but loses the sealed token in the same
statement (`revoked_at` set), so a dump holds nothing usable of it.
"""

from __future__ import annotations

from datetime import UTC, datetime

import asyncpg

from app.auth.delegations import Delegation
from app.auth.sealed import SealedRow

_REVOKE = (
    "UPDATE assist.delegations SET revoked_at = now(), ciphertext = NULL, nonce = NULL,"
    " wrapped_key = NULL, key_nonce = NULL, key_version = NULL"
    " WHERE id = $1 AND revoked_at IS NULL"
)


def _at(value: float | None) -> datetime | None:
    return None if value is None else datetime.fromtimestamp(value, UTC)


def _row(r: asyncpg.Record) -> Delegation:
    redeemed = r["last_redeemed_at"]
    return Delegation(
        id=str(r["id"]),
        person=str(r["person"]),
        purposes=frozenset(r["purposes"]),
        granted_at=r["granted_at"].timestamp(),
        expires_at=r["expires_at"].timestamp(),
        sealed=SealedRow(
            ciphertext=bytes(r["ciphertext"]),
            nonce=bytes(r["nonce"]),
            wrapped_key=bytes(r["wrapped_key"]),
            key_nonce=bytes(r["key_nonce"]),
            key_version=int(r["key_version"]),
        ),
        last_redeemed_at=None if redeemed is None else redeemed.timestamp(),
    )


class DbDelegationStore:
    """Connects on first use: the gate starts before its database answers."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._pool: asyncpg.Pool | None = None

    async def _db(self) -> asyncpg.Pool:
        if self._pool is None:
            self._pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=4)
        return self._pool

    async def put(self, row: Delegation, *, replaces: str | None) -> None:
        pool = await self._db()
        async with pool.acquire() as con, con.transaction():
            if replaces is not None:
                await con.execute(_REVOKE, replaces)
            await con.execute(
                "INSERT INTO assist.delegations (id, person, purposes, ciphertext, nonce,"
                " wrapped_key, key_nonce, key_version, granted_at, expires_at)"
                " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
                row.id,
                row.person,
                sorted(row.purposes),
                row.sealed.ciphertext,
                row.sealed.nonce,
                row.sealed.wrapped_key,
                row.sealed.key_nonce,
                row.sealed.key_version,
                _at(row.granted_at),
                _at(row.expires_at),
            )

    async def of(self, person: str) -> list[Delegation]:
        rows = await (await self._db()).fetch(
            "SELECT * FROM assist.delegations WHERE person = $1 AND revoked_at IS NULL"
            " ORDER BY granted_at",
            person,
        )
        return [_row(r) for r in rows]

    async def update(self, row: Delegation) -> None:
        """New purposes with the token sealed anew for them, under a row lock."""
        pool = await self._db()
        async with pool.acquire() as con, con.transaction():
            await con.execute(
                "SELECT 1 FROM assist.delegations WHERE id = $1 AND revoked_at IS NULL FOR UPDATE",
                row.id,
            )
            await con.execute(
                "UPDATE assist.delegations SET purposes = $2, ciphertext = $3, nonce = $4,"
                " wrapped_key = $5, key_nonce = $6, key_version = $7"
                " WHERE id = $1 AND revoked_at IS NULL",
                row.id,
                sorted(row.purposes),
                row.sealed.ciphertext,
                row.sealed.nonce,
                row.sealed.wrapped_key,
                row.sealed.key_nonce,
                row.sealed.key_version,
            )

    async def delete(self, delegation_id: str) -> None:
        await (await self._db()).execute(_REVOKE, delegation_id)
