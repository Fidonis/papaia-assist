"""Apply the SQL migrations of assist-db in order and create the service roles."""

from __future__ import annotations

import json
from collections.abc import Mapping
from importlib import resources

import asyncpg

ROLES = ("assist_api", "assist_core", "assist_reader", "assist_gate", "assist_timer")


def _read(sub: str) -> list[tuple[int, str]]:
    files = resources.files("app.db") / sub
    out = []
    for f in sorted(files.iterdir(), key=lambda p: p.name):
        if f.name.endswith(".sql"):
            out.append((int(f.name.split("_", 1)[0]), f.read_text(encoding="utf-8")))
    return out


def migrations() -> list[tuple[int, str]]:
    return _read("migrations")


def down_migrations() -> list[tuple[int, str]]:
    """One step back for every migration after the first (OP-06)."""
    return _read("migrations/down")


async def ensure_roles(con: asyncpg.Connection, passwords: Mapping[str, str]) -> None:
    for role in ROLES:
        exists = await con.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
        if not exists:
            # Role names are fixed above; the password is passed as a literal
            # because utility statements take no parameters.
            await con.execute(f"CREATE ROLE {role} LOGIN NOINHERIT")
        pw = passwords[role].replace("'", "''")
        await con.execute(f"ALTER ROLE {role} PASSWORD '{pw}'")


# Key of the advisory lock that keeps two schema steps apart (BE-12): a second
# `assist-migrate` started at the same time waits, then finds nothing to do.
LOCK_KEY = 0x6173_7369_7374_6D67


class MigrationError(RuntimeError):
    """The schema step cannot run; the database is left as it was."""


_BOOKKEEPING = (
    "CREATE TABLE IF NOT EXISTS public.assist_migrations "
    "(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
)


async def _applied(con: asyncpg.Connection) -> set[int]:
    return {r["version"] for r in await con.fetch("SELECT version FROM public.assist_migrations")}


async def migrate(con: asyncpg.Connection, passwords: Mapping[str, str]) -> list[int]:
    """Apply the missing migrations in one transaction under the schema lock (BE-12).

    A second run applies nothing. A database that holds migrations this release
    does not know (written by a newer release) is refused before any change; a
    failing migration rolls every step of this run back. Either way the step
    raises `MigrationError` and the services do not start.
    """
    known = migrations()
    applied: list[int] = []
    async with con.transaction():
        await con.execute("SELECT pg_advisory_xact_lock($1)", LOCK_KEY)
        await con.execute(_BOOKKEEPING)
        done = await _applied(con)
        unknown = sorted(done - {v for v, _ in known})
        if unknown:
            raise MigrationError(
                "the database holds migrations this release does not know: "
                f"{', '.join(map(str, unknown))} (this release ends at {known[-1][0]}); "
                "start the release that wrote them or restore a backup of this release"
            )
        await ensure_roles(con, passwords)
        for version, sql in known:
            if version in done:
                continue
            try:
                await con.execute(sql)
            except asyncpg.PostgresError as exc:
                raise MigrationError(
                    f"migration {version} failed ({type(exc).__name__}: {exc}); "
                    "the database is unchanged"
                ) from exc
            await con.execute("INSERT INTO public.assist_migrations (version) VALUES ($1)", version)
            applied.append(version)
    return applied


async def downgrade(con: asyncpg.Connection, *, to: int) -> list[int]:
    """Undo applied migrations above `to`, newest first, under the schema lock."""
    downs = dict(down_migrations())
    undone = []
    async with con.transaction():
        await con.execute("SELECT pg_advisory_xact_lock($1)", LOCK_KEY)
        for version in sorted(await _applied(con), reverse=True):
            if version <= to:
                break
            if version not in downs:
                raise MigrationError(f"migration {version} has no step back")
            await con.execute(downs[version])
            await con.execute("DELETE FROM public.assist_migrations WHERE version = $1", version)
            undone.append(version)
    return undone


# Tables whose owner column may still hold a channel id of an older
# installation. Tables added with the person id (source marks, chat lines,
# settings) were never keyed by a channel id.
REKEYED = {
    "memory_entries": "UPDATE assist.memory_entries SET owner = $2 WHERE owner = $1",
    "memory_deletions": "UPDATE assist.memory_deletions SET owner = $2 WHERE owner = $1",
}


async def rekey_owners(con: asyncpg.Connection, persons: Mapping[str, str]) -> dict[str, int]:
    """Rekey memory of an older installation from a channel id to the person id.

    `persons` maps channel ids to person ids (`ASSIST_MIGRATE_OWNERS`). The
    deletion log is rekeyed too, so a restore still removes what the person
    deleted. Runs with the owner role; the row rule is lifted for this
    transaction only. A rekey that changed rows is logged with its counts in
    the governance chain, without ids.
    """
    counts = dict.fromkeys(REKEYED, 0)
    async with con.transaction():
        await con.execute("ALTER TABLE assist.memory_entries NO FORCE ROW LEVEL SECURITY")
        for channel_id, person in sorted(persons.items()):
            if channel_id == person:
                continue
            for table, statement in REKEYED.items():
                status = await con.execute(statement, channel_id, person)
                counts[table] += int(status.split()[-1])
        await con.execute("ALTER TABLE assist.memory_entries FORCE ROW LEVEL SECURITY")
        if any(counts.values()):
            await con.execute(
                "SELECT assist.gov_append('memory.rekey', 'memory_entries', 'assist-migrate',"
                " $1::jsonb)",
                json.dumps(counts),
            )
    return counts
