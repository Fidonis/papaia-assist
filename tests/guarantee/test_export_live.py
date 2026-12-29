"""Information and export in one step, checked for completeness against the database (DS-08)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import asyncpg
import pytest

from app.channels.web import CHANNEL, room_of
from app.core.group_rooms import channel_room
from app.core.workflow_start import Draft
from app.db.export import export_person
from app.db.mutes import DbMutes
from app.db.persons import DbPersons
from app.db.stops import DbStopRegistry
from app.db.tools import DbToolStore
from app.db.workflows import DbDrafts

from .test_db_live import HOST, OWNER, PORT, _as, run

pytestmark = pytest.mark.live
PERSON_COLUMNS = {
    "owner",
    "person",
    "author",
    "approved_by",
    "set_by",
    "revoked_by",
    "actor",
    "object",
    "principal",
    "deputy",
    "delegator",
    "released_by",
    "decided_by",
    "created_by",
    "changed_by",
    "asked_by",
}
# Tables that name a person only through the room of her direct chat.
BY_DIRECT_ROOM = {"room_mutes", "workflow_drafts"}
SECRET = {"ciphertext", "nonce", "wrapped_key", "key_nonce"}


@pytest.mark.req("DS-08", "DS-06")
def test_export_covers_every_table_that_names_a_person() -> None:
    async def body(db: str) -> None:
        owner, api = await _as(db, OWNER[0]), await _as(db, "assist_api")
        try:
            await owner.execute(
                "INSERT INTO assist.memory_entries (owner, content, kind, origin_room, origin_msg,"
                " origin_at, label) VALUES ('anna', 'Kaffee schwarz', 'preference', 'dm',"
                " 'm1', now(), 'persoenlich'), ('ben', 'Tee', 'preference', 'dm', 'm2', now(),"
                " 'persoenlich')"
            )
            await owner.execute(
                "INSERT INTO assist.sealed_grants VALUES ('g-1', 'anna', 'mail', '\\x01',"
                " '\\x02', '\\x03', '\\x04', 1)"
            )
            await owner.execute(
                "SELECT assist.gov_append('grant.created', 'anna', 'anna', '{}'::jsonb)"
            )
            tables = {
                r["table_name"]
                for r in await owner.fetch(
                    "SELECT DISTINCT c.table_name FROM information_schema.columns c"
                    " JOIN information_schema.tables t USING (table_schema, table_name)"
                    " WHERE c.table_schema = 'assist' AND t.table_type = 'BASE TABLE'"
                    " AND c.column_name = ANY($1::text[])",
                    sorted(PERSON_COLUMNS),
                )
            } | BY_DIRECT_ROOM
            out = await export_person(api, caller="anna", person="anna")
            assert set(out["tables"]) == tables
            assert [r["content"] for r in out["tables"]["memory_entries"]] == ["Kaffee schwarz"]
            [grant] = out["tables"]["sealed_grants"]
            assert grant["grant_id"] == "g-1" and not SECRET & set(grant)
            assert [r["action"] for r in out["tables"]["governance"]] == ["grant.created"]
            with pytest.raises(PermissionError):
                await export_person(api, caller="erik", person="anna")
            gate = await _as(db, "assist_gate")
            try:
                with pytest.raises(Exception, match="permission denied"):
                    await gate.fetchval("SELECT assist.export_person('anna')")
            finally:
                await gate.close()
        finally:
            await owner.close()
            await api.close()

    run(body)


# Tables without a person column, each with the reason it needs no export.
WITHOUT_PERSON = {
    "audit_outbox": "audit rows until papaia-audit acknowledged them; the store holds them"
    " (GV-01, ADR 0051)",
    "audit_outbox_state": "the one counter of the audit outbox",
    "channel_tests": "a digest of the person and the time of a test message; deleted at the next"
    " count after 10 minutes (F-ASS-15, MF-12)",
    "erasure_proofs": "a digest of an erased person, time and counts only (ASS-11-A3)",
    "erasure_state": "the applied position of the erasure journal (ADR 0048)",
    "inbox": "event content only while it waits; emptied when handled (NF-09)",
    "inlet_seen": "webhook ids of due events for 24 hours; names no person (ADR 0041)",
    "reminder_deliveries": "keys of deliveries; the reminder is exported, deleting it deletes them",
    "room_checks": "a group room, a time and a number of rights checks; deleted after a minute"
    " (ASS-22-A11)",
    "room_mail_claims": "digests of sent room notices; they name neither reminder nor person"
    " (ADR 0058)",
    "usage_daily": "sums per day and function with a number of persons, never who (ADR 0056)",
    "usage_seen": "a digest of day, function, entry and person that counts a person once per row;"
    " deleted after two days by the counter (ADR 0056)",
    "web_sessions": "digests and sealed tokens of a page session; gone at its end (ADR 0061)",
}


@pytest.mark.req("DS-08", "SE-52")
def test_export_names_releases_requests_and_use_of_tools() -> None:
    async def body(db: str) -> None:
        owner, api = await _as(db, OWNER[0]), await _as(db, "assist_api")
        try:
            await owner.execute(
                "INSERT INTO assist.tool_releases (server, tool, pin, scope, released_by)"
                " VALUES ('wiki', 'search', 'sha256:a', 'persons', 'erik')"
            )
            await owner.execute(
                "INSERT INTO assist.tool_persons (server, tool, person, name, state, decided_by)"
                " VALUES ('wiki', 'search', 'anna', 'Anna', 'granted', 'erik')"
            )
            await owner.execute("INSERT INTO assist.tool_off VALUES ('anna', 'files')")
            await owner.execute(
                "INSERT INTO assist.tool_usage VALUES"
                " ('anna', '2026-11-20', 'wiki', 'search', 'ok', 3),"
                " ('ben', '2026-11-20', 'wiki', 'search', 'ok', 9)"
            )
            await owner.execute(
                "INSERT INTO assist.workflow_releases (workflow, pin, released_by)"
                " VALUES ('order', 'sha256:b', 'erik')"
            )
            anna = (await export_person(api, caller="anna", person="anna"))["tables"]
            erik = (await export_person(api, caller="erik", person="erik"))["tables"]
        finally:
            await owner.close()
            await api.close()
        assert [r["calls"] for r in anna["tool_usage"]] == [3]
        assert [r["server"] for r in anna["tool_off"]] == ["files"]
        assert [r["state"] for r in anna["tool_persons"]] == ["granted"]
        assert anna["tool_releases"] == [] and anna["workflow_releases"] == []
        # The administration finds what it released and decided.
        assert [r["tool"] for r in erik["tool_releases"]] == ["search"]
        assert [r["workflow"] for r in erik["workflow_releases"]] == ["order"]
        assert [r["person"] for r in erik["tool_persons"]] == ["anna"]
        assert erik["tool_usage"] == []

    run(body)


@pytest.mark.req("DS-08")
def test_every_table_without_a_person_column_is_named_with_a_reason() -> None:
    async def body(db: str) -> None:
        owner = await _as(db, OWNER[0])
        try:
            rows = await owner.fetch(
                "SELECT t.table_name, array_agg(c.column_name::text) AS cols"
                " FROM information_schema.tables t JOIN information_schema.columns c"
                " USING (table_schema, table_name)"
                " WHERE t.table_schema = 'assist' AND t.table_type = 'BASE TABLE'"
                " GROUP BY t.table_name"
            )
            without = {r["table_name"] for r in rows if not PERSON_COLUMNS & set(r["cols"])}
            assert without - BY_DIRECT_ROOM == set(WITHOUT_PERSON)
        finally:
            await owner.close()

    run(body)


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


async def _keep_direct_chat(db: str, person: str) -> None:
    """A mute and a workflow start not yet confirmed in the person's direct chat."""
    core = _dsn(db, "assist_core")
    await DbMutes(core).set("fido", CHANNEL, room_of(person), on=True)
    draft = Draft(workflow="order", expires=time.time() + 600)
    await DbDrafts(core).put("fido", room_of(person), draft)


@pytest.mark.req("DS-08", "DS-06")
def test_export_names_the_rows_that_hold_the_person_inside_a_value() -> None:
    async def body(db: str) -> None:
        api = await _as(db, "assist_api")
        try:
            stops = DbStopRegistry(api)
            await stops.set("installation", "*", by="erik")
            await stops.set("person", "anna", by="erik")
            await stops.lift("person", "anna", by="erik")
            await stops.set("person", "anna", by="erik")
            # A longer id that ends like hers is someone else.
            await stops.set("person", "joanna", by="erik")
            tools = DbToolStore(_dsn(db, "assist_gate"))
            await tools.release("wiki", "search", "sha256:a", "persons", "erik")
            await tools.settle("wiki", "search", "anna", "erik", grant=True)
            await tools.settle("wiki", "search", "anna", "erik", grant=False)
            await tools.settle("wiki", "search", "joanna", "erik", grant=True)
            await _keep_direct_chat(db, "anna")
            await _keep_direct_chat(db, "joanna")
            anna = (await export_person(api, caller="anna", person="anna"))["tables"]
            ben = (await export_person(api, caller="ben", person="ben"))["tables"]
        finally:
            await api.close()
        assert [(r["scope"], r["value"]) for r in anna["stops"]] == [("person", "anna")]
        assert sorted(r["action"] for r in anna["governance"]) == [
            "stop.lifted",
            "stop.set",
            "stop.set",
            "tool.granted",
            "tool.revoked",
        ]
        assert [r["room"] for r in anna["room_mutes"]] == [room_of("anna")]
        assert [r["room"] for r in anna["workflow_drafts"]] == [room_of("anna")]
        for table in ("stops", "governance", "room_mutes", "workflow_drafts"):
            assert ben[table] == [], table

    run(body)


@pytest.mark.req("DS-03")
def test_erasure_removes_the_halt_and_the_direct_chat_of_a_leaver() -> None:
    async def body(db: str) -> None:
        owner, api = await _as(db, OWNER[0]), await _as(db, "assist_api")
        core = await _as(db, "assist_core")
        try:
            stops = DbStopRegistry(api)
            await stops.set("person", "anna", by="erik")
            await stops.set("person", "ben", by="erik")
            # A halt of the organisation stays, whoever set it.
            await stops.set("action", "mail.send", by="anna")
            await _keep_direct_chat(db, "anna")
            await _keep_direct_chat(db, "ben")
            # The recorded assistant plays no part: the rows go by the room of her chat.
            await owner.execute(
                "SELECT assist.person_deactivate('anna', now() - interval '2 days',"
                " '@anna:x', 'other')"
            )
            async with core.transaction():
                await core.execute("SELECT set_config('assist.principal', 'anna', true)")
                counts = json.loads(await core.fetchval("SELECT assist.person_erase(now(), 1)"))
            halts = await owner.fetch("SELECT scope, value FROM assist.stops")
            mutes = await owner.fetch("SELECT room FROM assist.room_mutes")
            drafts = await owner.fetch("SELECT room FROM assist.workflow_drafts")
        finally:
            await owner.close()
            await api.close()
            await core.close()
        assert [counts[t] for t in ("stops", "room_mutes", "workflow_drafts")] == [1, 1, 1]
        assert sorted((r["scope"], r["value"]) for r in halts) == [
            ("action", "mail.send"),
            ("person", "ben"),
        ]
        assert [r["room"] for r in mutes] == [room_of("ben")]
        assert [r["room"] for r in drafts] == [room_of("ben")]

    run(body)


async def _keep_room(owner: asyncpg.Connection, room_id: str, *members: str) -> None:
    """A group room of the chat window with these members, the first one its creator."""
    await owner.execute(
        "INSERT INTO assist.rooms (id, name, owner, created_at) VALUES ($1, 'R', $2, now())",
        room_id,
        members[0],
    )
    for person in members:
        await owner.execute(
            "INSERT INTO assist.room_members (room, person, name, joined_at)"
            " VALUES ($1, $2, $2, now())",
            room_id,
            person,
        )


@pytest.mark.req("DS-03")
def test_erasure_of_a_leaver_keeps_what_others_hold_with_the_same_assistant() -> None:
    # One core serves all persons with one assistant (ADR 0060): its id says
    # nothing about whose row it is.
    async def body(db: str) -> None:
        owner, core = await _as(db, OWNER[0]), await _as(db, "assist_core")
        shared, alone = "a" * 32, "b" * 32
        try:
            await _keep_room(owner, shared, "anna", "ben")
            await _keep_room(owner, alone, "anna")
            mutes = DbMutes(_dsn(db, "assist_core"))
            for room_id in (shared, alone):
                await mutes.set("fido", CHANNEL, channel_room(room_id), on=True)
            await _keep_direct_chat(db, "anna")
            await _keep_direct_chat(db, "ben")
            await owner.execute(
                "SELECT assist.person_deactivate('anna', now() - interval '2 days',"
                " '@anna:x', 'fido')"
            )
            async with core.transaction():
                await core.execute("SELECT set_config('assist.principal', 'anna', true)")
                counts = json.loads(await core.fetchval("SELECT assist.person_erase(now(), 1)"))
            muted = await owner.fetch("SELECT room FROM assist.room_mutes")
            drafts = await owner.fetch("SELECT room FROM assist.workflow_drafts")
        finally:
            await owner.close()
            await core.close()
        # The mute of a room somebody is left in protects everyone in it and stays;
        # the room that goes with her takes its mute along.
        assert sorted(r["room"] for r in muted) == [channel_room(shared), room_of("ben")]
        assert [r["room"] for r in drafts] == [room_of("ben")]
        assert [counts[t] for t in ("rooms", "room_mutes", "workflow_drafts")] == [1, 2, 1]

    run(body)


def _readme_erasure() -> list[str]:
    """The SQL statements of the add-on's README, section "Erase a person who left"."""
    readme = Path(__file__).resolve().parents[2] / "deploy" / "papaia-addon" / "README.md"
    section = readme.read_text(encoding="utf-8").split("## Erase a person who left", 1)[1]
    blocks = re.findall(r"```sql\n(.*?)```", section.split("\n## ", 1)[0], re.S)
    sql = "\n".join(line for b in blocks for line in b.splitlines() if "\\set" not in line)
    return [s.strip() for s in sql.split(";") if s.strip()]


@pytest.mark.req("DS-03", "DS-05")
def test_the_statements_of_the_readme_erase_one_person_and_nobody_else() -> None:
    anna, ben = "a4a1e0d2-9b7f-4f3e-8a55-6d2b1c0e9f10", "b9e8f7a6-1b2c-4d3e-8f90-a1b2c3d4e5f6"

    async def tables(owner: asyncpg.Connection, person: str) -> set[str]:
        names = await owner.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'assist'")
        return {
            str(n["tablename"])
            for n in names
            if await owner.fetchval(
                f'SELECT count(*) FROM assist."{n["tablename"]}" t'  # noqa: S608 - own tables
                " WHERE strpos(t::text, $1) > 0",
                person,
            )
        }

    async def body(db: str) -> None:
        owner, api = await _as(db, OWNER[0]), await _as(db, "assist_api")
        try:
            for person in (anna, ben):
                await DbPersons(_dsn(db, "assist_api")).register(person)
                await DbStopRegistry(api).set("person", person, by="erik")
                await _keep_direct_chat(db, person)
                await _keep_room(owner, person[0] * 32, person)
                await owner.execute(
                    "INSERT INTO assist.delegations (id, person, purposes, ciphertext, nonce,"
                    " wrapped_key, key_nonce, key_version, granted_at, expires_at)"
                    " VALUES ($1, $1, ARRAY['assist.event'], '\\x00', '\\x00', '\\x00', '\\x00',"
                    " 1, now(), now() + interval '1 day')",
                    person,
                )
                await owner.execute(
                    "INSERT INTO assist.cases (id, principal, channel, data_class)"
                    " VALUES ($1, $1, 'web', 'internal')",
                    person,
                )
            before = await tables(owner, ben)
            assert len(before) >= 7 and before == await tables(owner, anna)  # noqa: PLR2004
            answers = [
                await owner.fetch(s.replace(":'person'", f"'{anna}'")) for s in _readme_erasure()
            ]
            # First the person is found, last the proof is.
            assert [len(a) for a in (answers[0], answers[-1])] == [1, 1]
            assert json.loads(answers[4][0][0])["persons"] == 1
            # The mark, and the append-only chain (ids and days, no content).
            assert await tables(owner, anna) == {"person_leavers", "governance"}
            assert await tables(owner, ben) == before
        finally:
            await owner.close()
            await api.close()

    run(body)
