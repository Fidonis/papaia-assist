"""Sessions of the pages in assist-db (ADR 0061, migration 0035).

The rows hold digests and sealed columns only; assist-api seals and opens them
(app.api.sessions). `take` deletes and returns in one statement, so of two
requests with the same id only one renews the session.
"""

from __future__ import annotations

from datetime import UTC, datetime

import asyncpg

from app.api.sessions import SessionRow
from app.auth.sealed import SealedRow

_COLUMNS = (
    "id_hash, person_ref, sid_ref, ciphertext, nonce, wrapped_key, key_nonce, key_version,"
    " refresh_at, expires_at"
)


def _at(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, UTC)


def _row(r: asyncpg.Record) -> SessionRow:
    return SessionRow(
        id_hash=r["id_hash"],
        person_ref=r["person_ref"],
        sid_ref=r["sid_ref"],
        sealed=SealedRow(
            ciphertext=bytes(r["ciphertext"]),
            nonce=bytes(r["nonce"]),
            wrapped_key=bytes(r["wrapped_key"]),
            key_nonce=bytes(r["key_nonce"]),
            key_version=int(r["key_version"]),
        ),
        refresh_at=r["refresh_at"].timestamp(),
        expires_at=r["expires_at"].timestamp(),
    )


class DbSessionRows:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def _con(self) -> asyncpg.Connection:
        return await asyncpg.connect(self.dsn)

    async def put(self, row: SessionRow) -> None:
        con = await self._con()
        try:
            await con.execute(
                f"INSERT INTO assist.web_sessions ({_COLUMNS})"  # noqa: S608 - fixed columns
                " VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
                row.id_hash,
                row.person_ref,
                row.sid_ref,
                row.sealed.ciphertext,
                row.sealed.nonce,
                row.sealed.wrapped_key,
                row.sealed.key_nonce,
                row.sealed.key_version,
                _at(row.refresh_at),
                _at(row.expires_at),
            )
        finally:
            await con.close()

    async def get(self, id_hash: str) -> SessionRow | None:
        con = await self._con()
        try:
            r = await con.fetchrow(
                f"SELECT {_COLUMNS} FROM assist.web_sessions WHERE id_hash = $1",  # noqa: S608
                id_hash,
            )
        finally:
            await con.close()
        return None if r is None else _row(r)

    async def take(self, id_hash: str) -> SessionRow | None:
        con = await self._con()
        try:
            r = await con.fetchrow(
                "DELETE FROM assist.web_sessions WHERE id_hash = $1"  # noqa: S608
                f" RETURNING {_COLUMNS}",
                id_hash,
            )
        finally:
            await con.close()
        return None if r is None else _row(r)

    async def end_sid(self, sid_ref: str) -> list[str]:
        con = await self._con()
        try:
            rows = await con.fetch(
                "DELETE FROM assist.web_sessions WHERE sid_ref = $1 AND sid_ref <> ''"
                " RETURNING person_ref",
                sid_ref,
            )
        finally:
            await con.close()
        return [r["person_ref"] for r in rows]

    async def end_person(self, person_ref: str) -> int:
        con = await self._con()
        try:
            status = await con.execute(
                "DELETE FROM assist.web_sessions WHERE person_ref = $1", person_ref
            )
        finally:
            await con.close()
        return int(str(status).rsplit(" ", 1)[-1])

    async def purge(self, now: float) -> int:
        con = await self._con()
        try:
            status = await con.execute(
                "DELETE FROM assist.web_sessions WHERE expires_at <= $1", _at(now)
            )
        finally:
            await con.close()
        return int(str(status).rsplit(" ", 1)[-1])
