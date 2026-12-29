"""Delegations of assist-gate in assist-db, table `assist.delegations` (ADR 0039).

Only the gate's role reads and writes the table. A replaced or revoked row
keeps its id, times and purposes but loses the sealed token in the same
statement (`revoked_at` set), so a dump holds nothing usable of it. Every change
runs under the lock of the person (`grant_lock`), which all processes share.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import asyncpg

from app.auth.delegations import Delegation
from app.auth.sealed import SealedRow
from app.db.grant_rows import _REVOKE, PersonRows, PersonStore, sealed_row

_OF = (
    "SELECT * FROM assist.delegations WHERE person = $1 AND revoked_at IS NULL ORDER BY granted_at"
)


def _at(value: float | None) -> datetime | None:
    return None if value is None else datetime.fromtimestamp(value, UTC)


def _sealed(row: SealedRow) -> tuple[bytes, bytes, bytes, bytes, int]:
    return row.ciphertext, row.nonce, row.wrapped_key, row.key_nonce, row.key_version


def _row(r: asyncpg.Record) -> Delegation:
    redeemed = r["last_redeemed_at"]
    return Delegation(
        id=str(r["id"]),
        person=str(r["person"]),
        purposes=frozenset(r["purposes"]),
        granted_at=r["granted_at"].timestamp(),
        expires_at=r["expires_at"].timestamp(),
        sealed=sealed_row(r),
        last_redeemed_at=None if redeemed is None else redeemed.timestamp(),
        wording=int(r["wording"]),
    )


class DelegationRows(PersonRows):
    """The rows on one connection: the one that holds the person's lock."""

    async def of(self, person: str) -> list[Delegation]:
        rows = await self.con.fetch(_OF, person)
        return [_row(r) for r in rows]

    async def put(self, row: Delegation, *, replaces: str | None) -> None:
        async with self.con.transaction():
            if replaces is not None:
                await self.con.execute(_REVOKE, replaces)
            await self.con.execute(
                "INSERT INTO assist.delegations (id, person, purposes, ciphertext, nonce,"
                " wrapped_key, key_nonce, key_version, granted_at, expires_at,"
                " wording) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)",
                row.id,
                row.person,
                sorted(row.purposes),
                *_sealed(row.sealed),
                _at(row.granted_at),
                _at(row.expires_at),
                row.wording,
            )

    async def update(self, row: Delegation) -> None:
        """New purposes with the token sealed anew for them."""
        await self.con.execute(
            "UPDATE assist.delegations SET purposes = $2, ciphertext = $3, nonce = $4,"
            " wrapped_key = $5, key_nonce = $6, key_version = $7"
            " WHERE id = $1 AND revoked_at IS NULL",
            row.id,
            sorted(row.purposes),
            *_sealed(row.sealed),
        )

    async def renewed(self, delegation_id: str, sealed: SealedRow) -> bool:
        """The next token in the place of this one; False: the delegation is gone.

        The times of the grant stay: a renewal never makes it last longer.
        """
        found = await self.con.fetchval(
            "UPDATE assist.delegations SET ciphertext = $2, nonce = $3, wrapped_key = $4,"
            " key_nonce = $5, key_version = $6, last_redeemed_at = now()"
            " WHERE id = $1 AND revoked_at IS NULL RETURNING 1",
            delegation_id,
            *_sealed(sealed),
        )
        return found is not None


class DbDelegationStore(PersonStore):
    async def of(self, person: str) -> list[Delegation]:
        return [_row(r) for r in await (await self.pools.pool()).fetch(_OF, person)]

    @asynccontextmanager
    async def locked(self, person: str, *, renewal: bool = False) -> AsyncIterator[DelegationRows]:
        async with self._held(person, renewal=renewal) as con:
            yield DelegationRows(con)
