"""Audit rows without a transaction reach the outbox and never hold a request (ADR 0051)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest

from app.auth.audit import AuditLog, for_papaia_audit
from app.auth.delegations import audit_row
from app.core.memory_log import WITH_EFFECT
from app.db.audit_outbox import Outbox
from app.db.audit_queue import AuditQueue, close_all

pytestmark = pytest.mark.req("SE-02")


class Db:
    """assist-db as the queue sees it: a connection that can be away."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.down = False
        self.tries = 0
        self.bad: Exception | None = None

    async def connect(self) -> Any:
        self.tries += 1
        if self.down:
            raise ConnectionRefusedError("assist-db at 10.0.0.7")
        return Con(self)


class Con:
    def __init__(self, db: Db) -> None:
        self.db = db

    def transaction(self) -> Con:
        return self

    async def __aenter__(self) -> Con:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def close(self, timeout: float | None = None) -> None:  # noqa: ASYNC109
        return None


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> Db:
    found = Db()

    async def append(_self: object, con: Con, event: dict[str, Any]) -> None:
        if con.db.down:
            raise ConnectionResetError
        if con.db.bad is not None:
            error, con.db.bad = con.db.bad, None
            raise error
        con.db.rows.append(event)

    monkeypatch.setattr(Outbox, "append", append)
    return found


def until(done: Callable[[], bool], seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "not reached in time"
        threading.Event().wait(0.01)


def row(n: int) -> dict[str, Any]:
    return {"operation": "delegation.grant", "correlation_id": f"c-{n}", "source_seq": n}


def test_rows_arrive_in_their_order_and_get_their_number_from_the_outbox(db: Db) -> None:
    q = AuditQueue("", connect=db.connect)
    for n in range(5):
        q.put(row(n))
    q.close()
    assert [r["correlation_id"] for r in db.rows] == [f"c-{n}" for n in range(5)]
    assert all("source_seq" not in r for r in db.rows)
    assert db.tries == 1


def test_while_the_database_is_away_nobody_waits_and_nothing_is_lost(
    db: Db, caplog: pytest.LogCaptureFixture
) -> None:
    db.down = True
    q = AuditQueue("", retry_s=0.02, connect=db.connect)
    start = time.monotonic()
    for n in range(3):
        q.put(row(n))
    assert time.monotonic() - start < 1
    until(lambda: db.tries > 2)
    db.down = False
    until(lambda: len(db.rows) == 3)
    q.close()
    assert [r["correlation_id"] for r in db.rows] == ["c-0", "c-1", "c-2"]
    # One line when it starts, whatever the number of tries, without an address.
    waits = [r.getMessage() for r in caplog.records if "wait for assist-db" in r.getMessage()]
    assert waits == ["audit rows wait for assist-db: ConnectionRefusedError"]


def test_a_full_queue_takes_no_more_and_says_so_once(
    db: Db, caplog: pytest.LogCaptureFixture
) -> None:
    db.down = True
    q = AuditQueue("", size=2, retry_s=30, connect=db.connect)
    q.put(row(0))
    until(lambda: db.tries == 1)  # the thread holds the first row and waits
    for n in range(1, 10):
        q.put(row(n))
    full = [r for r in caplog.records if "queue is full" in r.getMessage()]
    assert len(full) == 1
    q.close(timeout=2)
    assert "in this log only" in caplog.text


def test_a_row_outside_the_format_does_not_hold_the_next(
    db: Db, caplog: pytest.LogCaptureFixture
) -> None:
    from papaia_kit.audit import AuditEventError  # noqa: PLC0415

    db.bad = AuditEventError(["effect: unknown value"])
    q = AuditQueue("", connect=db.connect)
    q.put(row(1))
    q.put(row(2))
    q.close()
    assert [r["correlation_id"] for r in db.rows] == ["c-2"]
    assert "does not fit the format" in caplog.text


@pytest.mark.parametrize(
    "refusal",
    [
        asyncpg.NotNullViolationError("body"),
        asyncpg.DataError("invalid json"),
        UnicodeEncodeError("utf-8", "body \ud800", 5, 6, "surrogates not allowed"),
    ],
)
def test_a_row_the_database_refuses_does_not_hold_the_next(
    db: Db, caplog: pytest.LogCaptureFixture, refusal: Exception
) -> None:
    db.bad = refusal
    q = AuditQueue("", connect=db.connect)
    q.put(row(1))
    q.put(row(2))
    q.close()
    assert [r["correlation_id"] for r in db.rows] == ["c-2"]
    assert f"an audit row cannot be stored: {type(refusal).__name__}" in caplog.text
    assert "body" not in caplog.text and "invalid json" not in caplog.text


def test_the_end_of_the_process_writes_what_waits(db: Db, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    q = AuditQueue("", connect=db.connect)
    q.put(row(1))
    q.close()
    q.close()
    close_all()
    assert len(db.rows) == 1 and "in this log only" not in caplog.text


def test_every_row_is_in_the_log_and_the_ones_that_matter_go_to_papaia_audit() -> None:
    logged: list[dict[str, Any]] = []
    stored: list[dict[str, Any]] = []
    log = AuditLog(emit=logged.append, store=stored.append)
    log(audit_row("delegation_redeemed", "anna", "d1", "assist.tools"))
    log(audit_row("delegation_revoked", "anna", "d1"))
    log({"operation": "request", "result": "denied"})  # refused without a sign-in
    for operation in sorted(WITH_EFFECT):
        log({"operation": operation, "result": "denied"})  # written with its effect
    assert len(logged) == 3 + len(WITH_EFFECT)
    assert [r["event"] for r in stored] == ["delegation_redeemed", "delegation_revoked"]
    assert not for_papaia_audit({"operation": "request"})


def test_a_done_write_is_recorded_whatever_the_target_is_called() -> None:
    """An id no encoding takes is left out; the call it names is done and stays done."""
    logged: list[dict[str, Any]] = []
    AuditLog(emit=logged.append).tool_write(
        sub="anna",
        correlation_id="c-1",
        catalog_id="flow.use",
        aud="papaia-flow-use",
        operation="run_workflow",
        effect="write",
        object_ref={"type": "workflow", "id": "x\ud800"},
        refused=None,
    )
    [row] = logged
    assert (row["operation"], row["object_ref"], row["result"]) == ("run_workflow", None, "allowed")
