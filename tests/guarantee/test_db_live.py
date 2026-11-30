"""Database guarantees on the live development database (AR-08, AR-10, SE-52, FA-52).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import Awaitable, Callable

import asyncpg
import pytest

from app.db.migrate import ROLES, migrate

pytestmark = pytest.mark.live

# The port of the development database (docker/dev, ASSIST_DEV_DB_PORT).
HOST, PORT = "127.0.0.1", int(os.environ.get("ASSIST_DEV_DB_PORT", "56432"))
OWNER = ("assist_owner", "dev-only-db")
PASSWORDS = dict.fromkeys(ROLES, "dev-only-db")


async def _fresh() -> str:
    name = f"assist_t_{secrets.token_hex(4)}"
    con = await asyncpg.connect(
        host=HOST, port=PORT, user=OWNER[0], password=OWNER[1], database="assist"
    )
    try:
        await con.execute(f"CREATE DATABASE {name}")
    finally:
        await con.close()
    con = await asyncpg.connect(
        host=HOST, port=PORT, user=OWNER[0], password=OWNER[1], database=name
    )
    try:
        await con.execute(f"REVOKE ALL ON DATABASE {name} FROM PUBLIC")
        await migrate(con, PASSWORDS)
        for role in ROLES:
            await con.execute(f"GRANT CONNECT ON DATABASE {name} TO {role}")
    finally:
        await con.close()
    return name


async def _drop(name: str) -> None:
    con = await asyncpg.connect(
        host=HOST, port=PORT, user=OWNER[0], password=OWNER[1], database="assist"
    )
    try:
        await con.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await con.close()


async def _as(db: str, role: str) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=HOST, port=PORT, user=role, password="dev-only-db", database=db
    )


def run(fn: Callable[[str], Awaitable[None]]) -> None:
    async def main() -> None:
        db = await _fresh()
        try:
            await fn(db)
        finally:
            await _drop(db)

    asyncio.run(main())


async def _rows_as(con: asyncpg.Connection, principal: str) -> list[asyncpg.Record]:
    async with con.transaction():
        await con.execute("SELECT set_config('assist.principal', $1, true)", principal)
        return list(await con.fetch("SELECT owner, content FROM assist.memory_entries"))


async def _insert(con: asyncpg.Connection, principal: str, content: str) -> None:
    async with con.transaction():
        await con.execute("SELECT set_config('assist.principal', $1, true)", principal)
        await con.execute(
            "INSERT INTO assist.memory_entries (owner, content, kind, origin_room, origin_msg,"
            " origin_at) VALUES ($1, $2, 'preference', 'dm', 'm1', now())",
            principal,
            content,
        )


@pytest.mark.req("AR-10")
@pytest.mark.sector("N-01")
def test_other_principal_sees_no_row() -> None:
    async def body(db: str) -> None:
        core = await _as(db, "assist_core")
        try:
            await _insert(core, "anna", "Termine lieber vormittags")
            assert [r["owner"] for r in await _rows_as(core, "anna")] == ["anna"]
            assert await _rows_as(core, "ben") == []
            assert list(await core.fetch("SELECT * FROM assist.memory_entries")) == []
        finally:
            await core.close()

    run(body)


@pytest.mark.req("AR-10")
def test_insert_for_another_principal_is_refused() -> None:
    async def body(db: str) -> None:
        core = await _as(db, "assist_core")
        try:
            async with core.transaction():
                await core.execute("SELECT set_config('assist.principal', 'ben', true)")
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await core.execute(
                        "INSERT INTO assist.memory_entries (owner, content, kind, origin_room,"
                        " origin_msg, origin_at)"
                        " VALUES ('anna', 'x', 'fact', 'dm', 'm', now())"
                    )
        finally:
            await core.close()

    run(body)


@pytest.mark.req("AR-08")
@pytest.mark.parametrize("role", ["assist_api", "assist_core", "assist_reader"])
def test_only_the_gate_reads_sealed_grants(role: str) -> None:
    async def body(db: str) -> None:
        con = await _as(db, role)
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await con.fetch("SELECT * FROM assist.sealed_grants")
        finally:
            await con.close()

    run(body)


@pytest.mark.req("SE-52")
def test_governance_is_append_only_and_linked() -> None:
    async def body(db: str) -> None:
        api = await _as(db, "assist_api")
        try:
            await api.fetchval(
                "SELECT assist.gov_append('mandate.approved', 'mira', 'dora',"
                ' \'{"digest": "sha256:1"}\'::jsonb)'
            )
            await api.fetchval(
                "SELECT assist.gov_append('stop.set', 'installation', 'erik', '{}'::jsonb)"
            )
            rows = await api.fetch("SELECT seq, prev, hash FROM assist.governance ORDER BY seq")
            assert rows[1]["prev"] == rows[0]["hash"]
            for stmt in (
                "UPDATE assist.governance SET actor = 'x'",
                "DELETE FROM assist.governance",
                "INSERT INTO assist.governance VALUES (9, now(), 'a.b', 'o', 'x',"
                " '{}', '\\x00', '\\x00')",
            ):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await api.execute(stmt)
            with pytest.raises(asyncpg.RaiseError):
                await api.fetchval("SELECT assist.gov_append('x', 'o', 'a', '{}'::jsonb)")
        finally:
            await api.close()

    run(body)


@pytest.mark.req("AR-08")
def test_reader_cannot_touch_any_table() -> None:
    async def body(db: str) -> None:
        reader = await _as(db, "assist_reader")
        try:
            for query in (
                "SELECT * FROM assist.memory_entries",
                "SELECT * FROM assist.mandates",
                "SELECT * FROM assist.stops",
                "SELECT * FROM assist.governance",
            ):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await reader.fetch(query)
        finally:
            await reader.close()

    run(body)
