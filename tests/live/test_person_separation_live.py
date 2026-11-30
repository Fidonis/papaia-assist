"""Strict separation per person in assist-db (ASS-02-A1, ASS-02-A4, ASS-04-A4; AR-10).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import asyncpg
import pytest
from guarantee.test_db_live import HOST, PORT, _as, _insert, run

from app.core.history import ChatHistory
from app.db.export import export_person
from app.db.web_chat import DbWebChat

pytestmark = pytest.mark.live

# Fixed statements, one per table of a person's conversation and memory.
TABLES = {
    "memory_entries": "SELECT * FROM assist.memory_entries",
    "web_chat_lines": "SELECT * FROM assist.web_chat_lines",
    "web_chat_waiting": "SELECT * FROM assist.web_chat_waiting",
}


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


async def _fill(db: str) -> None:
    chat = DbWebChat(_dsn(db, "assist_api"))
    await chat.add("anna", "person", "Bitte MARKE-C-A", "k1")
    await chat.add("anna", "assistant", "Gern.", "k2")
    await chat.set_waiting("anna", on=True)
    await chat.add("ben", "person", "Bens Zeile", "k3")
    core = await _as(db, "assist_core")
    try:
        await _insert(core, "anna", "MARKE-G-A")
    finally:
        await core.close()


# What each role may read at all; the waiting mark is assist-api's alone.
READS = {
    "assist_core": ("memory_entries", "web_chat_lines"),
    "assist_api": ("memory_entries", "web_chat_lines", "web_chat_waiting"),
}


@pytest.mark.req("AR-10")
@pytest.mark.parametrize("role", sorted(READS))
def test_without_a_person_in_the_transaction_every_person_table_is_empty(role: str) -> None:
    async def body(db: str) -> None:
        await _fill(db)
        con = await _as(db, role)
        try:
            for table in READS[role]:
                assert list(await con.fetch(TABLES[table])) == [], table
            for table in set(TABLES) - set(READS[role]):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await con.fetch(TABLES[table])
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', 'ben', true)")
                for table in READS[role]:
                    rows = await con.fetch(TABLES[table])
                    assert "MARKE" not in str([dict(r) for r in rows]), table
        finally:
            await con.close()

    run(body)


@pytest.mark.req("AR-10", "SE-06")
def test_ben_reads_writes_and_deletes_nothing_of_anna_in_the_chat() -> None:
    async def body(db: str) -> None:
        await _fill(db)
        chat = DbWebChat(_dsn(db, "assist_api"))
        assert [ln.text for ln in await chat.lines("ben")] == ["Bens Zeile"]
        assert not await chat.waiting("ben")
        await chat.clear("ben")
        assert [ln.text for ln in await chat.lines("anna")] == ["Bitte MARKE-C-A", "Gern."]
        api = await _as(db, "assist_api")
        try:
            async with api.transaction():
                await api.execute("SELECT set_config('assist.principal', 'ben', true)")
                deleted = await api.execute("DELETE FROM assist.web_chat_lines")
                assert deleted == "DELETE 0"
                with pytest.raises(Exception, match="row-level security"):
                    await api.execute(
                        "INSERT INTO assist.web_chat_lines (person, sender, body, key)"
                        " VALUES ('anna', 'person', 'untergeschoben', 'k9')"
                    )
            out = (await export_person(api, caller="ben", person="ben"))["tables"]
            assert "MARKE" not in str(out)
            mine = (await export_person(api, caller="anna", person="anna"))["tables"]
            assert [r["body"] for r in mine["web_chat_lines"]] == ["Bitte MARKE-C-A", "Gern."]
            assert [r["content"] for r in mine["memory_entries"]] == ["MARKE-G-A"]
        finally:
            await api.close()

    run(body)


@pytest.mark.req("AR-10", "FA-52")
def test_the_core_reads_only_the_persons_own_lines_and_none_after_deletion() -> None:
    async def body(db: str) -> None:
        await _fill(db)
        history = ChatHistory(DbWebChat(_dsn(db, "assist_core")))
        lines = await history.before("anna", "web:anna", "k9")
        assert [(x.role, x.text) for x in lines] == [
            ("user", "Bitte MARKE-C-A"),
            ("assistant", "Gern."),
        ]
        assert await history.before("ben", "web:anna", "k9") == []
        assert [x.text for x in await history.before("ben", "web:ben", "k9")] == ["Bens Zeile"]
        core = await _as(db, "assist_core")
        try:
            for stmt in (
                "DELETE FROM assist.web_chat_lines",
                "INSERT INTO assist.web_chat_lines (person, sender, body, key)"
                " VALUES ('anna', 'person', 'x', 'k8')",
            ):
                with pytest.raises(Exception, match="permission denied"):
                    await core.execute(stmt)
        finally:
            await core.close()
        await DbWebChat(_dsn(db, "assist_api")).clear("anna")
        assert await history.before("anna", "web:anna", "k9") == []

    run(body)
