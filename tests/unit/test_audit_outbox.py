"""The kit's audit writer on asyncpg (GV-01, PLT-19; ADR 0051).

The kit's statements run with numbered parameters on the tables of the
schema `assist`; a row is appended in the caller's transaction and nothing
is committed by the writer. Only assist-api delivers, and only with the
client certificate of the platform PKI.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from papaia_kit.audit import AuditEventError
from papaia_kit.audit.outbox import OutboxStatements

from app.core import memory_log as ml
from app.db.audit_outbox import Outbox, _statement, delivering_outbox


class FakeCon:
    """Answers the kit's statements as assist-db would; records what it was sent."""

    def __init__(self) -> None:
        self.seq = 0
        self.sent: list[tuple[str, tuple[Any, ...]]] = []
        self.rows: dict[int, tuple[str, str]] = {}

    async def fetch(self, sql: str, *params: Any) -> list[tuple[Any, ...]]:
        self.sent.append((sql, params))
        if sql.startswith("UPDATE assist.audit_outbox_state"):
            self.seq += 1
            return [(self.seq,)]
        if sql.startswith("INSERT INTO assist.audit_outbox "):
            self.rows[params[0]] = (params[1], params[2])
            return []
        raise AssertionError(sql)


def test_the_kits_statements_get_numbered_parameters_on_the_schema() -> None:
    sql = OutboxStatements.for_dialect("postgres")
    assert _statement(sql.insert) == (
        "INSERT INTO assist.audit_outbox (source_seq, created_at, body) VALUES ($1, $2, $3)"
    )
    assert _statement(sql.next_seq).startswith(
        "UPDATE assist.audit_outbox_state SET last_source_seq"
    )
    assert _statement(sql.select_batch).endswith(
        "FROM assist.audit_outbox ORDER BY source_seq LIMIT $1"
    )
    assert _statement(sql.delete) == "DELETE FROM assist.audit_outbox WHERE source_seq = $1"


@pytest.mark.req("SE-52")
def test_a_row_is_appended_with_a_gapless_number_and_a_bad_one_writes_nothing() -> None:
    con = FakeCon()
    outbox = Outbox("postgresql://unused")
    note = ml.by_person(
        ml.CHANGED, sub="anna", azp="papaia-me", correlation_id="c", at=1.8e9, entry="4"
    )
    assert asyncio.run(outbox.append(con, note.event)) == 1
    assert asyncio.run(outbox.append(con, note.event)) == 2
    assert sorted(con.rows) == [1, 2]
    with pytest.raises(AuditEventError):
        asyncio.run(outbox.append(con, {**note.event, "text": "Inhalt"}))
    assert sorted(con.rows) == [1, 2] and con.seq == 2
    assert not any("COMMIT" in sql.upper() for sql, _ in con.sent)


@pytest.mark.req("SE-52")
def test_a_service_that_only_appends_never_delivers() -> None:
    with pytest.raises(RuntimeError):
        asyncio.run(Outbox("postgresql://unused").run(asyncio.Event()))


@pytest.mark.req("SE-52")
def test_delivery_needs_the_database_and_the_pki_and_only_https() -> None:
    assert delivering_outbox({}, "/pki/papaia-assist/assist-api") is None
    assert delivering_outbox({"ASSIST_DB_DSN": "postgresql://x"}, None) is None
    with pytest.raises((ValueError, OSError)):
        # Missing certificate files are refused at construction (kit transport).
        delivering_outbox({"ASSIST_DB_DSN": "postgresql://x"}, "/nonexistent/assist-api")
    with pytest.raises((ValueError, OSError)):
        delivering_outbox(
            {"ASSIST_DB_DSN": "postgresql://x", "PAPAIA_AUDIT_INGEST_URL": "http://papaia-audit"},
            "/nonexistent/assist-api",
        )
