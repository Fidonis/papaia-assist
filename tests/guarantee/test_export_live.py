"""Information and export in one step, checked for completeness against the database (DS-08)."""

from __future__ import annotations

import pytest

from app.db.export import export_person

from .test_db_live import OWNER, _as, run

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
}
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
            }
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
    "erasure_proofs": "a digest of an erased person, time and counts only (ASS-11-A3)",
    "inbox": "event content only while it waits; emptied when handled (NF-09)",
    "inlet_seen": "webhook ids of due events for 24 hours; names no person (ADR 0041)",
    "reminder_deliveries": "keys of deliveries; the reminder is exported, deleting it deletes them",
    "room_mutes": "room identifiers of a mute only; who set it is not stored (FA-03)",
    "workflow_drafts": "values of a start not yet confirmed, per room; gone at its end (SE-22)",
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
            assert without == set(WITHOUT_PERSON)
        finally:
            await owner.close()

    run(body)
