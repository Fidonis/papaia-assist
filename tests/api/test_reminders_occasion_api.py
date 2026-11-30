"""Reminders on an occasion in the archive over assist-api (F-ASS-13; ASS-15).

The gate here is a stand-in for the signed calls of assist-api to assist-gate:
it answers each person with the names and documents that person may read, and
"held" for a person without the delegation `assist.event`. The due service
reaches assist-api with a signed `occasion_check` job.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core import due_event
from app.core import occasions as occ
from app.core.occasions import Event, Occasion, OccasionHeldError
from app.core.platform_tools import ToolError
from app.core.reminders import Job, MemoryReminders
from app.services.main import occasion_settings

from .asgi import Client

SECRET = b"t" * 32
START = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
ARCHIVE = "mcp-paperless"
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"}), azp="assist-web"),
    "t-ben": Caller("ben", frozenset({"assist-member"}), azp="assist-web"),
}
ANNA = {"Authorization": "Bearer t-anna"}
BEN = {"Authorization": "Bearer t-ben"}
RULE = {
    "text": "Rechnung prüfen",
    "condition": {"correspondent_id": 17, "document_type_id": 4},
    "mode": "einmalig",
}


@dataclass
class Gate:
    delegated: set[str] = field(default_factory=lambda: {"anna", "ben"})
    docs: list[tuple[str, frozenset[str]]] = field(default_factory=list)
    away: bool = False
    asked: list[str] = field(default_factory=list)

    def _check(self, person: str) -> None:
        if self.away:
            raise ToolError("ASSIST-TOOLS-UNREACHABLE")
        if person not in self.delegated:
            raise OccasionHeldError
        self.asked.append(person)

    async def occasion_names(self, person: str, catalog_id: str) -> dict[str, dict[int, str]]:
        self._check(person)
        assert catalog_id == ARCHIVE
        correspondents = {17: "Lieferant Y"} if person == "anna" else {18: "Stadtwerke"}
        return {"correspondent": correspondents, "document_type": {4: "Rechnung"}, "tag": {}}

    async def occasion_search(self, person: str, occasion: Occasion) -> list[Event]:
        self._check(person)
        return [
            Event(ARCHIVE, rid, START + timedelta(minutes=1), "m1")
            for rid, readers in self.docs
            if person in readers
        ]

    async def occasion_visible(self, person: str, event: Event) -> bool:
        self._check(person)
        return any(rid == event.resource_id and person in r for rid, r in self.docs)


class Clock:
    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at


def _client(gate: Gate | None = None) -> tuple[Client, Installation, Clock, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    clock = Clock()
    s = Installation(
        chat=MemoryWebChat(),
        reminders=MemoryReminders(),
        due_secret=SECRET,
        clock=clock,
        audit=AuditLog(emit=rows.append),
        occasion_gate=gate if gate is not None else Gate(),
        occasion_archive=ARCHIVE,
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, clock, rows


def _create(c: Client, body: dict[str, Any] = RULE, who: dict[str, str] = ANNA) -> Any:
    return c.post(
        "/api/v1/me/reminders/occasion",
        headers={**who, "Idempotency-Key": uuid.uuid4().hex},
        json=body,
    )


def _check(c: Client, s: Installation, clock: Clock) -> list[Any]:
    """One round of the due service: every due job goes to /internal/due."""
    clock.at += timedelta(seconds=occ.CHECK_S)
    jobs: list[Job] = []

    async def keep(job: Job) -> bool:
        jobs.append(job)
        return False

    store = s.reminders
    assert isinstance(store, MemoryReminders)
    asyncio.run(store.fire_due(clock.at, keep))
    out = []
    for job in jobs:
        body = due_event.encode(job)
        headers = due_event.sign(
            SECRET, body, now=clock.at.timestamp(), webhook_id=uuid.uuid4().hex
        )
        r = c.post(due_event.PATH, content=body, headers=headers)
        out.append(r)
        if r.status_code == 200:  # noqa: PLR2004
            asyncio.run(store.fire_due(clock.at, _mark(job)))
    return out


def _mark(done: Job) -> Any:
    async def send(job: Job) -> bool:
        return job.job_id == done.job_id

    return send


def _lines(s: Installation, person: str) -> list[str]:
    return [ln.text for ln in asyncio.run(s.chat.lines(person))]


@pytest.mark.req("FA-61")
def test_the_proposal_shows_the_condition_sentence_and_stores_nothing() -> None:
    c, s, _, _ = _client()
    r = c.post(
        "/api/v1/me/reminders/occasion/proposal",
        headers={**ANNA, "Accept-Language": "de", "Idempotency-Key": "p1"},
        json=RULE,
    )
    assert r.status_code == 200, r.text
    card = r.json()["card"]
    assert (
        card["condition"] == "Wenn im Archiv ein Dokument von Lieferant Y der Art Rechnung eingeht"
    )
    assert card["check"] == "Geprüft wird etwa alle 5 Minuten."
    assert asyncio.run(s.reminders.listing("anna")) == []


@pytest.mark.req("FA-61")
def test_a_correspondent_the_person_does_not_see_is_refused() -> None:
    c, s, _, _ = _client()
    r = _create(c, RULE, BEN)
    assert r.status_code == 422
    assert r.json()["code"] == "ASSIST-OCCASION-UNKNOWN"
    assert asyncio.run(s.reminders.listing("ben")) == []


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    "body",
    [
        {**RULE, "condition": {"correspondent_id": True}},
        {**RULE, "condition": {"correspondent_id": "17"}},
        {**RULE, "condition": {"correspondent_id": 17, "query": 1}},
        {**RULE, "mode": "immer"},
        {**RULE, "extra": 1},
        {"text": "x", "mode": "einmalig"},
    ],
)
def test_a_body_with_wrong_or_unknown_fields_is_refused(body: dict[str, Any]) -> None:
    c, s, _, _ = _client()
    r = _create(c, body)
    assert r.status_code == 422, r.text
    assert asyncio.run(s.reminders.listing("anna")) == []


@pytest.mark.req("FA-61")
def test_without_the_delegation_the_authorisation_card_comes_first() -> None:
    gate = Gate(delegated=set())
    c, s, _, _ = _client(gate)
    r = _create(c)
    assert r.status_code == 409
    assert r.json()["code"] == "ASSIST-OCCASION-HELD"
    assert r.json()["link"] == "assistant:delegation"
    assert asyncio.run(s.reminders.listing("anna")) == []


@pytest.mark.req("FA-61")
def test_without_an_archive_the_routes_answer_not_found() -> None:
    c, _, _, _ = _client()
    app_state = Installation(chat=MemoryWebChat())
    c = Client(create_app(app_state, StaticVerifier(TOKENS)))
    assert _create(c).status_code == 404


@pytest.mark.req("FA-61")
def test_saving_writes_one_audit_row_and_a_check_delivers_once_with_the_reference() -> None:
    gate = Gate(docs=[("42", frozenset({"anna"}))])
    c, s, clock, rows = _client(gate)
    r = _create(c)
    assert r.status_code == 201, r.text
    rid = r.json()["card"]["id"]
    [row] = [x for x in rows if x.get("operation") == "reminder_occasion_create"]
    assert row["sub"] == "anna" and row["effect"] == "write"
    rows.clear()
    answers = _check(c, s, clock)
    assert [a.status_code for a in answers] == [200]
    [line] = _lines(s, "anna")
    assert "Rechnung prüfen" in line and "42" in line
    [delivery] = rows
    assert delivery["operation"] == "reminder_deliver" and delivery["sub"] == "anna"
    # The row names the operation, never the document or the text.
    assert "object_ref" not in delivery and "document" not in json.dumps(rows)
    assert "Rechnung" not in json.dumps(rows)
    _check(c, s, clock)
    assert len(_lines(s, "anna")) == 1
    listed = c.get("/api/v1/me/reminders", headers=ANNA).json()["reminders"]
    assert [(x["id"], x["trigger"], x["state"]) for x in listed] == [(rid, "anlass", "zugestellt")]


@pytest.mark.req("FA-61")
def test_a_document_only_ben_reads_gives_anna_no_line_and_no_row() -> None:
    gate = Gate(docs=[("43", frozenset({"ben"}))])
    c, s, clock, rows = _client(gate)
    assert _create(c).status_code == 201
    rows.clear()
    for _ in range(3):
        _check(c, s, clock)
    assert _lines(s, "anna") == []
    assert rows == []
    assert set(gate.asked) == {"anna"}


@pytest.mark.req("FA-61")
def test_a_withdrawn_delegation_holds_the_rule_with_one_notice_and_one_row() -> None:
    gate = Gate()
    c, s, clock, rows = _client(gate)
    assert _create(c).status_code == 201
    gate.delegated.clear()
    rows.clear()
    for _ in range(2):
        _check(c, s, clock)
    assert len(_lines(s, "anna")) == 1
    [row] = rows
    assert row["operation"] == "reminder_hold"
    assert row["object_ref"] == {"type": "person", "id": "anna"}
    listed = c.get("/api/v1/me/reminders", headers=ANNA).json()["reminders"]
    assert listed[0]["state"] == "angehalten"


@pytest.mark.req("FA-61")
def test_an_unreachable_archive_keeps_the_job() -> None:
    gate = Gate(docs=[("44", frozenset({"anna"}))])
    c, s, clock, _ = _client(gate)
    assert _create(c).status_code == 201
    gate.away = True
    [answer] = _check(c, s, clock)
    assert answer.status_code == 503
    gate.away = False
    assert [a.status_code for a in _check(c, s, clock)] == [200]
    assert len(_lines(s, "anna")) == 1


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    ("env", "fine"),
    [
        ({}, True),
        ({"ASSIST_OCCASION_ARCHIVE": "mcp-paperless", "ASSIST_OCCASION_CHECK_S": "600"}, True),
        ({"ASSIST_OCCASION_ARCHIVE": "Bad Name"}, False),
        ({"ASSIST_OCCASION_CHECK_S": "5"}, False),
        ({"ASSIST_OCCASION_CHECK_S": "x"}, False),
    ],
)
def test_the_occasion_settings_are_checked_at_the_start(env: dict[str, str], fine: bool) -> None:
    if fine:
        out = occasion_settings(env)
        assert out["occasion_check_s"] == int(env.get("ASSIST_OCCASION_CHECK_S", "300"))
    else:
        with pytest.raises(SystemExit):
            occasion_settings(env)
