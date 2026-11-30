"""Reminders on the end of a Flow run over assist-api (F-ASS-13, F-ASS-26; ASS-15-A4).

Anna saves "sag mir Bescheid, wenn der Lauf X fertig ist". Flow is the
stand-in of its sender: it posts the signed notice to `/hooks/flow` when the
run ended. The due service then hands in the job the notice planned, and the
reminder goes to Anna's preferred channel with the reference to the run.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from standins import flow_notify

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core import due_event
from app.core.flow_notice import PATH
from app.core.reminders import Job, MemoryReminders

from .asgi import Client

SECRET = b"t" * 32
NOTICE_SECRET = b"s" * 32
START = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
ANNA_ID = "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"
BEN_ID = "0b9d6c1e-52aa-4c59-8f0e-2f6a9d3c1e77"
TOKENS = {
    "t-anna": Caller(ANNA_ID, frozenset({"assist-member"}), azp="assist-web"),
    "t-ben": Caller(BEN_ID, frozenset({"assist-member"}), azp="assist-web"),
    "t-guest": Caller("guest", frozenset(), azp="assist-web"),
}
ANNA = {"Authorization": "Bearer t-anna"}
BEN = {"Authorization": "Bearer t-ben"}
RULE = {"text": "Angebot nachfassen", "run": "4711"}
ROUTE = "/api/v1/me/reminders/run"


class Clock:
    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at


def _client(*, flow: bool = True) -> tuple[Client, Installation, Clock, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    clock = Clock()
    s = Installation(
        chat=MemoryWebChat(),
        reminders=MemoryReminders(),
        due_secret=SECRET,
        clock=clock,
        audit=AuditLog(emit=rows.append),
        flow_notice_secret=NOTICE_SECRET if flow else b"",
        flow_console=flow_notify.CONSOLE,
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, clock, rows


def _save(c: Client, who: dict[str, str] = ANNA, **body: Any) -> httpx.Response:
    return c.post(
        ROUTE,
        headers={**who, "Accept-Language": "de", "Idempotency-Key": uuid.uuid4().hex},
        json={**RULE, **body},
    )


def _notice(c: Client, delivery: int, person: str = ANNA_ID, **fields: Any) -> httpx.Response:
    envelope = flow_notify.event(delivery, person, "Ablauf offer abgeschlossen", **fields)
    body, headers = flow_notify.signed(envelope, NOTICE_SECRET)
    return c.post(PATH, content=body, headers=headers)


def _due(c: Client, s: Installation, at: datetime) -> list[httpx.Response]:
    answers: list[httpx.Response] = []

    async def post(job: Job) -> bool:
        body = due_event.encode(job)
        headers = due_event.sign(SECRET, body, now=at.timestamp(), webhook_id=uuid.uuid4().hex)
        r = await asyncio.to_thread(c.post, due_event.PATH, content=body, headers=headers)
        answers.append(r)
        return bool(r.status_code < 300)  # noqa: PLR2004

    store = s.reminders
    assert isinstance(store, MemoryReminders)
    asyncio.run(store.fire_due(at, post))
    return answers


def _lines(s: Installation, person: str) -> list[str]:
    return [ln.text for ln in asyncio.run(s.chat.lines(person)) if ln.sender == "assistant"]


@pytest.mark.req("FA-61", "SE-52")
def test_saving_a_rule_on_a_run_shows_its_condition_and_writes_one_audit_row() -> None:
    c, s, _, rows = _client()
    r = _save(c)
    assert r.status_code == 201, r.text
    card = r.json()["card"]
    assert card["condition"] == "Wenn der Lauf 4711 in Flow beendet ist"
    assert card["trigger"] == "anlass" and card["structure"] == {"run": "4711"}
    [row] = rows
    assert row["operation"] == "reminder_run_create" and row["effect"] == "write"
    assert row["sub"] == ANNA_ID and row["object_ref"] == {"type": "reminder", "id": card["id"]}
    assert "Angebot" not in json.dumps(rows)
    [listed] = c.get("/api/v1/me/reminders", headers=ANNA).json()["reminders"]
    assert listed["id"] == card["id"] and listed["line"] == "Waiting for the occasion."
    assert c.get("/api/v1/me/reminders", headers=BEN).json()["reminders"] == []
    assert s.reminders is not None


@pytest.mark.req("FA-61", "SE-56")
@pytest.mark.parametrize(
    "body",
    [
        {"run": "0"},
        {"run": "04711"},
        {"run": 4711},
        {"run": "9" * 20},
        {"text": ""},
        {"query": "x"},
    ],
)
def test_a_rule_of_another_shape_is_refused_and_stores_nothing(body: dict[str, Any]) -> None:
    c, _, _, rows = _client()
    r = _save(c, **body)
    assert r.status_code == 422, r.text
    assert rows == []
    assert c.get("/api/v1/me/reminders", headers=ANNA).json()["reminders"] == []


@pytest.mark.req("FA-61")
def test_without_flow_there_is_no_rule_on_a_run_and_a_person_without_the_role_none() -> None:
    c, _, _, _ = _client(flow=False)
    r = _save(c)
    assert r.status_code == 404 and r.json()["code"] == "ASSIST-OCCASION-RUN-UNAVAILABLE"
    c, _, _, _ = _client()
    assert _save(c, {"Authorization": "Bearer t-guest"}).status_code == 403


@pytest.mark.req("FA-61", "FA-63", "SE-52")
def test_the_notice_of_the_ended_run_gives_one_reminder_in_the_preferred_channel() -> None:
    # ASS-15-A4: Flow installed; Anna has "sag mir Bescheid, wenn der Lauf 4711 fertig
    # ist"; the run ends, Flow delivers the notice; exactly one reminder with the
    # reference to the run.
    c, s, clock, rows = _client()
    rid = _save(c).json()["card"]["id"]
    ben = _save(c, BEN).json()["card"]["id"]
    rows.clear()
    clock.at = START + timedelta(hours=1)
    r = _notice(c, 1, kind="completed", run=4711)
    assert r.status_code == 200 and r.json()["code"] == "ASSIST-NOTICE-SHOWN"
    due = [row for row in rows if row["operation"] == "reminder_run_due"]
    assert [(row["object_ref"], row["detail"]) for row in due] == [
        ({"type": "person", "id": ANNA_ID}, {"objects": ["reminders", "timer_jobs"], "count": 1})
    ]
    assert due[0]["correlation_id"] == r.headers["X-Correlation-Id"]
    assert due[0]["service_account"] == "papaia-flow"
    # The repeat of the delivery and a later notice about the run add nothing.
    assert _notice(c, 1, kind="completed", run=4711).status_code == 200
    assert _notice(c, 2, kind="completed", run=4711).status_code == 200
    [answer] = _due(c, s, clock.at + timedelta(seconds=15))
    assert answer.json()["code"] == "ASSIST-DUE-DELIVERED"
    # Without an address from the catalog the run is named by its number.
    assert _lines(s, ANNA_ID) == ["Erinnerung: Angebot nachfassen\nVerweis: Lauf 4711 in Flow"]
    listed = c.get("/api/v1/me/reminders", headers=ANNA).json()["reminders"]
    reminders = {x["id"]: x for x in listed}
    assert reminders[rid]["state"] == "zugestellt"
    assert reminders[rid]["delivered"]["channel"] == "chat"
    # Ben's rule on the same number waits: the notice was Anna's.
    [benr] = c.get("/api/v1/me/reminders", headers=BEN).json()["reminders"]
    assert benr["id"] == ben and benr["state"] == "geplant"
    assert _due(c, s, clock.at + timedelta(hours=2)) == []
