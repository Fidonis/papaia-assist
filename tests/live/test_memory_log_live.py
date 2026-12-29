"""The log of memory operations and the audit outbox in assist-db (ASS-10, PLT-19; ADR 0051).

Each run creates a fresh database on the development server and drops it.
Checked here: the line and the audit row commit or roll back with the
operation; an attempt on another person's entry reaches her log, never the
caller's; no service reads the owner index; the services append to the
outbox and only assist-api reads and deletes it; the delivery deletes a row
only after the acknowledgement.
"""

from __future__ import annotations

import asyncio
import json

import asyncpg
import pytest
from guarantee.test_db_live import _drop

from app.auth.audit import AuditLog
from app.auth.delegations import audit_row
from app.core import memory_log as ml
from app.db.audit_outbox import Outbox
from app.db.audit_queue import AuditQueue
from app.db.shared import DbShared
from live.test_memory_model_live import _dsn, _entry, _fresh_at, _owner

pytestmark = pytest.mark.live

MARK = "MARKE-P-L"
AT = 1_800_000_000.0


def _created() -> ml.Note:
    return ml.by_service(
        ml.CREATED, person="anna", service="assist-core", correlation_id="c-1", at=AT
    )


def _refused(sub: str, entry: str) -> ml.Note:
    return ml.refused(
        sub=sub,
        roles=frozenset({"assist-admin"}),
        azp="papaia-me",
        correlation_id="c-2",
        at=AT,
        entry=entry,
    )


async def _outbox(db: str) -> list[dict[str, object]]:
    con = await _owner(db)
    try:
        rows = await con.fetch("SELECT source_seq, body FROM assist.audit_outbox ORDER BY 1")
    finally:
        await con.close()
    return [{**json.loads(r["body"]), "_seq": r["source_seq"]} for r in rows]


@pytest.mark.req("SE-41", "SE-52")
def test_operations_write_line_and_row_together_and_a_refusal_reaches_the_owner() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            api = DbShared(_dsn(db, "assist_api"), actor="assist-api")
            eid = await core.remember(_entry("anna", f"Projekt {MARK}."), _created())
            # ada (administration) names anna's id; then a missing one.
            await api.memory_refused("ada", _refused("ada", str(eid)))
            await api.memory_refused("ada", _refused("ada", "999999"))
            changed = ml.by_person(
                ml.CHANGED,
                sub="anna",
                azp="papaia-me",
                correlation_id="c-3",
                at=AT,
                entry=str(eid),
            )
            assert await api.correct("anna", eid, f"Projekt {MARK}.", "Neu.", changed)
            await api.forget(
                "anna",
                eid,
                ml.by_person(
                    ml.DELETED,
                    sub="anna",
                    azp="papaia-me",
                    correlation_id="c-4",
                    at=AT,
                    entry=str(eid),
                ),
            )
            lines = await api.memory_log("anna")
            assert [(ln.operation, ln.entry, ln.role) for ln in lines] == [
                ("deleted", str(eid), None),
                ("changed", str(eid), None),
                ("refused", str(eid), "assist-admin"),
                ("created", str(eid), None),
            ]
            assert await api.memory_log("ada") == []
            rows = await _outbox(db)
            assert [r["_seq"] for r in rows] == [1, 2, 3, 4, 5]
            assert [(r["operation"], r["result"]) for r in rows] == [
                ("memory_create", "allowed"),
                ("me_memory_item", "denied"),
                ("me_memory_item", "denied"),
                ("me_memory_update", "allowed"),
                ("me_memory_delete", "allowed"),
            ]
            assert MARK not in json.dumps(rows)
        finally:
            await _drop(db)

    asyncio.run(body())


@pytest.mark.req("SE-52")
def test_an_operation_and_its_row_roll_back_together() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            api = DbShared(_dsn(db, "assist_api"), actor="assist-api")
            eid = await core.remember(_entry("anna", "Kurze Antworten."))
            bad = ml.by_person(
                ml.DELETED,
                sub="anna",
                azp="papaia-me",
                correlation_id="c",
                at=AT,
                entry=str(eid),
            )
            bad.event["detail"] = {"objects": ["memory_entries"], "text": "Inhalt"}
            with pytest.raises(Exception):  # noqa: B017, PT011 - the kit's refusal
                await api.forget("anna", eid, bad)
            assert [i for i, _ in await core.memory("anna")] == [eid]
            assert await api.memory_log("anna") == []
            assert await _outbox(db) == []
        finally:
            await _drop(db)

    asyncio.run(body())


@pytest.mark.req("SE-41", "AR-10")
def test_no_service_reads_the_owner_index_and_only_assist_api_reads_the_outbox() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            await core.remember(_entry("anna", "Kurze Antworten."), _created())
            for role in ("assist_api", "assist_core", "assist_gate", "assist_timer"):
                con = await asyncpg.connect(_dsn(db, role))
                try:
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await con.fetch("SELECT * FROM assist.memory_entry_owners")
                    if role != "assist_api":
                        with pytest.raises(asyncpg.InsufficientPrivilegeError):
                            await con.fetch("SELECT * FROM assist.audit_outbox")
                    else:
                        with pytest.raises(asyncpg.InsufficientPrivilegeError):
                            await con.execute("UPDATE assist.audit_outbox SET body = '{}'")
                        # Without the person set, the log shows nothing.
                        assert await con.fetch("SELECT * FROM assist.memory_log") == []
                finally:
                    await con.close()
        finally:
            await _drop(db)

    asyncio.run(body())


class _Ack:
    """papaia-audit in small: acknowledges every row of a batch in order."""

    def __init__(self) -> None:
        self.batches: list[bytes] = []

    async def send(self, body: bytes) -> bytes:
        self.batches.append(body)
        rows = [json.loads(line) for line in body.decode().splitlines()]
        ack = [{"source_seq": r["source_seq"], "seq": 100 + r["source_seq"]} for r in rows]
        return json.dumps({"acknowledged": ack}).encode()


@pytest.mark.req("SE-52")
def test_assist_api_delivers_in_order_and_deletes_only_acknowledged_rows() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            for text in ("Eins.", "Zwei."):
                await core.remember(_entry("anna", text), _created())
            ingest = _Ack()
            outbox = Outbox(_dsn(db, "assist_api"), ingest)
            result = await outbox.writer.deliver_once()
            assert (result.sent, result.acknowledged, result.error) == (2, 2, None)
            [batch] = ingest.batches
            assert [json.loads(x)["source_seq"] for x in batch.decode().splitlines()] == [1, 2]
            assert await _outbox(db) == []
        finally:
            await _drop(db)

    asyncio.run(body())


@pytest.mark.req("SE-02", "SE-41")
def test_the_gate_appends_its_rows_through_the_queue_and_reads_none() -> None:
    """The real outbox and the rights of migration 0047, not a stand-in."""

    async def rows(db: str) -> list[dict[str, object]]:
        queue = AuditQueue(_dsn(db, "assist_gate"))
        gate = AuditLog(writer="papaia-assist/assist-gate", emit=lambda _: None, store=queue.put)
        gate(audit_row("delegation_redeemed", "anna", "d1", "assist.tools"))
        gate(audit_row("delegation_revoked", "anna", "d1"))
        # As `gate_tools` writes a release and a confirmed call: ids of the catalog.
        gate.operation(
            sub="anna",
            operation="tool_release",
            effect="write",
            catalog_id="flow.use",
            correlation_id="c-8",
        )
        gate.tool_write(
            sub="anna",
            correlation_id="c-9",
            catalog_id="flow.use",
            aud="papaia-flow-use",
            operation="run_workflow",
            effect="write",
            object_ref={"type": "workflow", "id": "wf-1"},
            refused=None,
        )
        gate.tool_write(
            sub="anna",
            correlation_id="c-10",
            catalog_id="flow.use",
            aud="papaia-flow-use",
            operation="run_workflow",
            effect="write",
            object_ref=None,
            refused="ASSIST-TOOLS-FAILED",
        )
        await asyncio.to_thread(queue.close)
        con = await asyncpg.connect(_dsn(db, "assist_gate"))
        try:
            for statement in (
                "SELECT * FROM assist.audit_outbox",
                "DELETE FROM assist.audit_outbox",
            ):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await con.execute(statement)
        finally:
            await con.close()
        return await _outbox(db)

    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            stored = await rows(db)
            assert [r["_seq"] for r in stored] == [1, 2, 3, 4, 5]
            assert {r["writer"] for r in stored} == {"papaia-assist/assist-gate"}
            assert [(r["operation"], r["result"]) for r in stored] == [
                ("delegation.redeem", "allowed"),
                ("delegation.lost", "allowed"),
                ("tool_release", "allowed"),
                ("run_workflow", "allowed"),
                ("run_workflow", "denied"),
            ]
            assert stored[2]["catalog_id"] == "flow.use"
        finally:
            await _drop(db)

    asyncio.run(body())
