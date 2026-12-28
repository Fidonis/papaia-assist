"""Group rooms against a live database (migrations 0030 and 0033, ADR 0054, 0057).

Each run creates a fresh database on the development server and drops it. The
row rule shows rooms only to members (ASS-21-A3), the room lock serialises a
join with the release of an answer (ASS-23-A1), the deletion run removes old
lines (ASS-21-A5) and the step back to migration 29 works. A note on
withheld content and a read mark are rows of their person alone (ASS-24-A1).
"""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from collections.abc import Awaitable, Callable

import asyncpg
import pytest

from app.core.group_rooms import GroupRooms, Stamp
from app.core.turn import WITHHELD_PART
from app.db.migrate import ROLES, downgrade, migrate, migrations
from app.db.rooms import DbRoomStore

pytestmark = pytest.mark.live

# The port of the development database (docker/dev, ASSIST_DEV_DB_PORT).
HOST, PORT = "127.0.0.1", int(os.environ.get("ASSIST_DEV_DB_PORT", "56432"))
OWNER = ("assist_owner", "dev-only-db")
PASSWORDS = dict.fromkeys(ROLES, "dev-only-db")
TABLES = ("rooms", "room_members", "room_messages", "room_asks")


async def _owner(db: str) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=HOST, port=PORT, user=OWNER[0], password=OWNER[1], database=db
    )


async def _fresh() -> str:
    name = f"assist_t_{secrets.token_hex(4)}"
    con = await _owner("assist")
    try:
        await con.execute(f"CREATE DATABASE {name}")
    finally:
        await con.close()
    con = await _owner(name)
    try:
        await con.execute(f"REVOKE ALL ON DATABASE {name} FROM PUBLIC")
        await migrate(con, PASSWORDS)
        for role in ROLES:
            await con.execute(f"GRANT CONNECT ON DATABASE {name} TO {role}")
    finally:
        await con.close()
    return name


async def _drop(name: str) -> None:
    con = await _owner("assist")
    try:
        await con.execute(f"DROP DATABASE {name} WITH (FORCE)")
    finally:
        await con.close()


def _dsn(db: str, role: str = "assist_api") -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


async def _rows_as(db: str, person: str | None) -> dict[str, int]:
    con = await asyncpg.connect(_dsn(db))
    try:
        async with con.transaction():
            if person is not None:
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
            return {t: int(await con.fetchval(f"SELECT count(*) FROM assist.{t}")) for t in TABLES}  # noqa: S608
    finally:
        await con.close()


def _live(body: Callable[[str], Awaitable[None]]) -> None:
    async def go() -> None:
        db = await _fresh()
        try:
            await body(db)
        finally:
            await _drop(db)

    asyncio.run(go())


@pytest.mark.req("SE-10", "AR-10")
def test_only_members_see_a_room_and_its_lines() -> None:
    async def body(db: str) -> None:
        g = GroupRooms(DbRoomStore(_dsn(db)))
        room = await g.create("anna", "Anna", "Projekt Nord")
        await g.add(room.id, "anna", "ben", "Ben")
        await g.add(room.id, "anna", "cem", "Cem")
        await g.say(room.id, "anna", "Guten Morgen", "k1")
        for p in ("ben", "cem"):
            assert [s.text for s in await g.view(room.id, p)] == ["Guten Morgen"]
        assert await g.rooms_of("dora") == []
        assert await g.store.room(room.id, "dora") is None
        assert await g.store.lines(room.id, "dora") == []
        assert await _rows_as(db, "dora") == dict.fromkeys(TABLES, 0)
        assert await _rows_as(db, None) == dict.fromkeys(TABLES, 0)
        # Dora cannot write a line into the room either.
        con = await asyncpg.connect(_dsn(db))
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with con.transaction():
                    await con.execute("SELECT set_config('assist.principal', 'dora', true)")
                    await con.execute(
                        "INSERT INTO assist.room_messages (room, sender, author, body, key)"
                        " VALUES ($1, 'person', 'dora', 'x', 'kd')",
                        room.id,
                    )
        finally:
            await con.close()
        # ASS-21-A4: cem leaves, anna removes ben.
        await g.remove(room.id, "cem", "cem")
        await g.remove(room.id, "anna", "ben")
        assert [m.person for m in (await g.visible(room.id, "anna")).members] == ["anna"]
        assert await g.rooms_of("ben") == [] and await g.rooms_of("cem") == []

    _live(body)


async def _insert_member(db: str, person: str, room: str) -> None:
    """`person` writes her own member row into `room`, with the right to manage it."""
    con = await asyncpg.connect(_dsn(db))
    try:
        async with con.transaction():
            await con.execute("SELECT set_config('assist.principal', $1, true)", person)
            await con.execute(
                "INSERT INTO assist.room_members (room, person, name, manager)"
                " VALUES ($1, $2, 'X', true)",
                room,
                person,
            )
    finally:
        await con.close()


@pytest.mark.req("SE-10", "AR-10")
def test_nobody_writes_herself_into_a_room_she_is_no_member_of() -> None:
    # Only the first row of the creator may be her own; nobody else joins herself,
    # and the creator who left does not come back by herself either.
    async def body(db: str) -> None:
        g = GroupRooms(DbRoomStore(_dsn(db)))
        room = await g.create("anna", "Anna", "Projekt Nord")
        await g.add(room.id, "anna", "ben", "Ben")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_member(db, "dora", room.id)
        await g.remove(room.id, "anna", "anna")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_member(db, "anna", room.id)
        assert [m.person for m in (await g.visible(room.id, "ben")).members] == ["ben"]

    _live(body)


@pytest.mark.req("SE-10", "SE-12")
def test_a_join_while_the_answer_waits_means_a_new_round() -> None:
    async def body(db: str) -> None:
        g = GroupRooms(DbRoomStore(_dsn(db)))
        room = await g.create("anna", "Anna", "Projekt Nord")
        await g.add(room.id, "anna", "ben", "Ben")
        ask = await g.ask(room.id, "anna", "Was steht in D-ab?", "q1")
        await g.add(room.id, "anna", "cem", "Cem")
        out = await g.release(room.id, ask.delivery_keys()[0], "[D-ab]")
        assert out.kind == "again" and out.ask is not None
        assert out.question == "Was steht in D-ab?"
        assert (await g.release(room.id, ask.delivery_keys()[0], "[D-ab]")).kind == "stale"
        done = await g.release(room.id, out.ask.delivery_keys()[0], "[D-alle]")
        assert done.kind == "sent" and done.line is not None
        assert done.line.stamp is not None
        assert done.line.stamp.members == frozenset({"anna", "ben", "cem"})
        assert [s.text for s in await g.view(room.id, "cem") if s.sender == "assistant"] == [
            "[D-alle]"
        ]

    _live(body)


@pytest.mark.req("SE-10")
def test_an_answered_round_is_not_asked_again_after_a_join() -> None:
    async def body(db: str) -> None:
        g = GroupRooms(DbRoomStore(_dsn(db)))
        room = await g.create("anna", "Anna", "Projekt Nord")
        await g.add(room.id, "anna", "ben", "Ben")
        keys = (await g.ask(room.id, "anna", "Frage", "q1")).delivery_keys()
        assert (await g.release(room.id, keys[0], "[D-ab]")).kind == "sent"
        assert (await g.release(room.id, keys[1], "[D-ab] mehr")).kind == "sent"
        await g.add(room.id, "anna", "cem", "Cem")
        assert (await g.release(room.id, keys[0], "[D-ab]")).kind == "stale"
        assert (await g.release(room.id, keys[2], "[D-ab] noch")).kind == "stale"
        said = [s.text for s in await g.view(room.id, "anna") if s.sender == "assistant"]
        assert said == ["[D-ab]", "[D-ab] mehr"]

    _live(body)


@pytest.mark.req("SE-10")
def test_the_lock_holds_a_join_until_the_answer_is_kept() -> None:
    async def body(db: str) -> None:
        store = DbRoomStore(_dsn(db))
        g = GroupRooms(store)
        room = await g.create("anna", "Anna", "Projekt Nord")
        await g.add(room.id, "anna", "ben", "Ben")
        ask = await g.ask(room.id, "anna", "Frage", "q1")
        async with store.locked(room.id, "anna") as locked:
            assert locked is not None
            join = asyncio.create_task(g.add(room.id, "anna", "cem", "Cem"))
            await asyncio.sleep(0.3)
            assert not join.done()  # waits for the lock
            stamp = Stamp(locked.members, int(time.time()))
            line = await locked.answer("[D-ab]", ask.delivery_keys()[0], stamp, "anna")
            assert line is not None
        await join
        assert [s.placeholder for s in await g.view(room.id, "cem") if s.sender == "assistant"] == [
            True
        ]

    _live(body)


@pytest.mark.req("DS-05")
def test_the_deletion_run_removes_old_lines_and_the_step_back_works() -> None:
    async def body(db: str) -> None:
        g = GroupRooms(DbRoomStore(_dsn(db)))
        room = await g.create("anna", "Anna", "Projekt Nord")
        await g.say(room.id, "anna", "alt", "k-old")
        con = await _owner(db)
        try:
            await con.execute("UPDATE assist.room_messages SET at = now() - interval '100 days'")
        finally:
            await con.close()
        await g.say(room.id, "anna", "neu", "k-new")
        assert await g.purge() == 1
        assert [s.text for s in await g.view(room.id, "anna")] == ["neu"]
        con = await _owner(db)
        try:
            later = [v for v, _ in migrations() if v > 29]
            assert await downgrade(con, to=29) == later[::-1]
            assert await con.fetchval("SELECT to_regclass('assist.rooms')") is None
            assert await migrate(con, PASSWORDS) == later
        finally:
            await con.close()

    _live(body)


async def _own_rows(db: str, person: str, table: str) -> int:
    con = await asyncpg.connect(_dsn(db))
    try:
        async with con.transaction():
            await con.execute("SELECT set_config('assist.principal', $1, true)", person)
            return int(await con.fetchval(f"SELECT count(*) FROM assist.{table}"))  # noqa: S608
    finally:
        await con.close()


@pytest.mark.req("SE-10", "SE-12", "AR-10")
def test_the_note_and_the_read_mark_are_rows_of_their_person_alone() -> None:
    # ASS-24-A1 in the database: ben and cem get no row of anna's note.
    async def body(db: str) -> None:
        g = GroupRooms(DbRoomStore(_dsn(db)))
        room = await g.create("anna", "Anna", "Projekt Nord")
        await g.add(room.id, "anna", "ben", "Ben")
        await g.add(room.id, "anna", "cem", "Cem")
        ask = await g.ask(room.id, "anna", "Was steht in D-ab?", "q1")
        assert (await g.release(room.id, ask.key("answer"), "[D-alle]")).kind == "sent"
        assert (await g.release(room.id, ask.key(WITHHELD_PART), "x")).kind == "notice"
        assert [s.sender for s in await g.view(room.id, "anna")][-1] == "notice"
        for p in ("ben", "cem"):
            assert all(s.sender != "notice" for s in await g.view(room.id, p))
            assert await _own_rows(db, p, "room_notices") == 0
        assert await _own_rows(db, "anna", "room_notices") == 1
        await g.opened(room.id, "ben")
        assert await _own_rows(db, "ben", "room_reads") == 1
        assert await _own_rows(db, "anna", "room_reads") == 0
        # Ben cannot write a note or a read mark for anna.
        con = await asyncpg.connect(_dsn(db))
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with con.transaction():
                    await con.execute("SELECT set_config('assist.principal', 'ben', true)")
                    await con.execute(
                        "INSERT INTO assist.room_reads (room, person, since, seen)"
                        " VALUES ($1, 'anna', 0, 0)",
                        room.id,
                    )
        finally:
            await con.close()
        # Leaving takes the person's own rows with her membership.
        await g.remove(room.id, "ben", "ben")
        await g.remove(room.id, "anna", "anna")
        con = await _owner(db)
        try:
            assert await con.fetchval("SELECT count(*) FROM assist.room_reads") == 0
            assert await con.fetchval("SELECT count(*) FROM assist.room_notices") == 0
        finally:
            await con.close()

    _live(body)
