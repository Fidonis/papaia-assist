"""The memory model in assist-db (ASS-06-A1, ASS-06-A3, ASS-11-A1, ASS-11-A3; FA-50, DS-05).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import asyncpg
import pytest
from guarantee.test_db_live import HOST, OWNER, PASSWORDS, PORT, _drop

from app.core.content import DataClass
from app.core.memory import PERSONAL, SOURCE, MemoryEntry, SourceRef
from app.core.shared import ERASED_TABLES
from app.db.migrate import ROLES, ensure_roles, migrate, migrations, rekey_owners
from app.db.shared import DbShared

pytestmark = pytest.mark.live

DAY = 86_400
# In the past: the database clamps every clock it is handed to its own now().
AT = int(time.time()) - 60 * DAY


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


async def _owner(db: str) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=HOST, port=PORT, user=OWNER[0], password=OWNER[1], database=db
    )


async def _fresh_at(version: int) -> str:
    """A database with the migrations up to `version` only, as an older release left it."""
    name = f"assist_m_{datetime.now(UTC).strftime('%H%M%S%f')}"
    con = await _owner("assist")
    try:
        await con.execute(f"CREATE DATABASE {name}")
    finally:
        await con.close()
    con = await _owner(name)
    try:
        await ensure_roles(con, PASSWORDS)
        await con.execute(
            "CREATE TABLE public.assist_migrations "
            "(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        for v, sql in migrations():
            if v > version:
                break
            await con.execute(sql)
            await con.execute("INSERT INTO public.assist_migrations (version) VALUES ($1)", v)
        for role in ROLES:
            await con.execute(f"GRANT CONNECT ON DATABASE {name} TO {role}")
    finally:
        await con.close()
    return name


def _entry(owner: str, content: str, **kw: object) -> MemoryEntry:
    base = MemoryEntry(
        owner,
        content,
        "preference",
        "web:" + owner,
        "k1",
        AT,
        PERSONAL,
        True,
        AT + 400 * DAY,
        False,
    )
    from dataclasses import replace  # noqa: PLC0415

    return replace(base, **{"created_at": AT, **kw})  # type: ignore[arg-type]


@pytest.mark.req("FA-50")
def test_old_entries_are_migrated_personal_and_rekeyed_to_the_person() -> None:
    async def body() -> None:
        db = await _fresh_at(17)
        try:
            con = await _owner(db)
            try:
                for owner in ("@anna:example.test", "ben"):
                    async with con.transaction():
                        await con.execute("SELECT set_config('assist.principal', $1, true)", owner)
                        await con.execute(
                            "INSERT INTO assist.memory_entries (owner, content, kind,"
                            " origin_room, origin_msg, origin_at, visibility)"
                            " VALUES ($1, 'Kaffee schwarz', 'preference', 'dm', 'm1', now(), $2)",
                            owner,
                            f"person:{owner}",
                        )
                assert await migrate(con, PASSWORDS) == [v for v, _ in migrations() if v > 17]
                assert await rekey_owners(con, {"@anna:example.test": "anna"}) == {
                    "memory_entries": 1,
                    "memory_deletions": 0,
                }
                # The rekey is logged with its counts in the governance chain.
                detail = await con.fetchval(
                    "SELECT detail FROM assist.governance WHERE action = 'memory.rekey'"
                )
                assert json.loads(detail) == {"memory_entries": 1, "memory_deletions": 0}
            finally:
                await con.close()
            shared = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            for person in ("anna", "ben"):
                [(_, e)] = await shared.memory(person)
                assert (e.owner, e.label, e.content) == (person, PERSONAL, "Kaffee schwarz")
                assert e.purpose and e.created_at == e.origin_at
                assert e.expires_at == e.origin_at + 1095 * DAY
            assert await shared.memory("@anna:example.test") == []
        finally:
            await _drop(db)

    import asyncio  # noqa: PLC0415

    asyncio.run(body())


@pytest.mark.req("FA-50", "DS-05", "DS-03")
def test_label_expiry_and_erasure_in_the_database() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            ref = SourceRef("mail", "message", "d-a", DataClass.CONFIDENTIAL)
            await core.remember(
                _entry(
                    "anna", "MARKE-Q", label=SOURCE, source_refs=(ref,), data_class=ref.data_class
                )
            )
            await core.remember(_entry("anna", "MARKE-G", created_at=int(time.time()) - DAY))
            await core.remember(_entry("ben", "MARKE-B"))
            await core.mark_sources("anna", "web:anna", (ref,))
            [(_, q), _g] = await core.memory("anna")
            assert (q.label, q.source_refs, q.data_class) == (
                SOURCE,
                (ref,),
                DataClass.CONFIDENTIAL,
            )
            assert await core.recent_sources("anna", "web:anna", turns=5) == [ref]
            # ASS-11-A1: due entries are gone from every table, with reason expiry.
            assert await core.expire_memory("anna", now=time.time(), max_days=30) == 1
            # A clock ahead of the database expires nothing early.
            assert await core.expire_memory("anna", now=AT + 500 * DAY, max_days=1095) == 0
            assert [e.content for _, e in await core.memory("anna")] == ["MARKE-G"]
            con = await _owner(db)
            try:
                assert (
                    await con.fetchval(
                        "SELECT count(*) FROM assist.memory_deletions WHERE reason = 'expiry'"
                    )
                    == 1
                )
                await con.execute(
                    "SELECT assist.person_deactivate('anna', $1, '@anna:x', 'vera')",
                    _ts(AT),
                )
            finally:
                await con.close()
            await _erase_leaver(db, core)
        finally:
            await _drop(db)

    import asyncio  # noqa: PLC0415

    asyncio.run(body())


async def _erase_leaver(db: str, core: DbShared) -> None:
    """ASS-11-A3: erased after the period, once, with a proof of counts only."""
    assert await core.deactivated("anna") == AT
    # A clock ahead of the database does not shorten the period.
    with pytest.raises(asyncpg.RaiseError, match="leaver period"):
        await core.erase_person(
            "anna",
            now=AT + 90 * DAY,
            after_days=61,
        )
    con = await _owner(db)
    try:
        await con.execute(
            "INSERT INTO assist.cases (id, principal, channel, data_class)"
            " VALUES ('c1', '@anna:x', 'web', 'internal'),"
            " ('c2', '@ben:x', 'web', 'internal')"
        )
        await con.execute(
            "INSERT INTO assist.delegations (id, person, purposes, ciphertext, nonce,"
            " wrapped_key, key_nonce, key_version, granted_at, expires_at)"
            " VALUES ('g1', 'anna', ARRAY['assist.event'], '\\x00', '\\x00',"
            " '\\x00', '\\x00', 1, now(), now() + interval '1 day')"
        )
        await con.execute(
            "INSERT INTO assist.room_mutes (assistant, instance, room)"
            " VALUES ('vera', 'web', 'web:anna'), ('vera', 'web', 'web:ben'),"
            " ('vera', 'web', 'room:r1')"
        )
    finally:
        await con.close()
    counts = await core.erase_person("anna", now=AT + 31 * DAY, after_days=30)
    assert counts is not None
    assert {k: v for k, v in counts.items() if v} == {
        "memory_entries": 1,
        # The owner index of the entry (ADR 0051).
        "memory_entry_owners": 1,
        "memory_source_marks": 1,
        "cases": 1,
        "delegations": 1,
        "room_mutes": 1,
    }
    assert set(counts) == set(ERASED_TABLES)
    assert await core.memory("anna") == []
    assert [e.content for _, e in await core.memory("ben")] == ["MARKE-B"]
    # Erased once: a second run writes no second proof.
    assert (
        await core.erase_person(
            "anna",
            now=AT + 32 * DAY,
            after_days=30,
        )
        is None
    )
    con = await _owner(db)
    try:
        assert await con.fetchval("SELECT count(*) FROM assist.cases") == 1
        # The same assistant for all (ADR 0060): only her direct chat went.
        muted = await con.fetch("SELECT room FROM assist.room_mutes ORDER BY room")
        assert [r["room"] for r in muted] == ["room:r1", "web:ben"]
        raw = await con.fetchval("SELECT counts FROM assist.erasure_proofs")
        assert json.loads(raw) == counts
        assert await con.fetchval("SELECT count(*) FROM assist.erasure_proofs") == 1
        assert "anna" not in json.dumps(
            [dict(r) for r in await con.fetch("SELECT * FROM assist.erasure_proofs")],
            default=str,
        )
    finally:
        await con.close()


def _ts(at: int) -> datetime:
    return datetime.fromtimestamp(at, UTC)
