"""Reminders by time over assist-api (F-ASS-12, F-ASS-14; ASS-13, ASS-14).

A person creates a reminder with a sentence of time; the card names the
resolved moment. The due service reaches assist-api only with a signed event
`{job_id, kind, due_at}` at `/internal/due`; the line goes to the window of the
reminder's owner, whom the store names, never the event.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from ipaddress import ip_network
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core import due_event
from app.core import reminders as rem
from app.core.reminders import Job, MemoryReminders
from app.services.main import reminder_settings

from .asgi import Client

SECRET = b"t" * 32
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)  # 15:00 in Berlin
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"}), azp="assist-web"),
    "t-ben": Caller("ben", frozenset({"assist-member"}), azp="assist-web"),
}
ANNA = {"Authorization": "Bearer t-anna"}
BEN = {"Authorization": "Bearer t-ben"}


class Clock:
    def __init__(self) -> None:
        self.at = FRIDAY

    def __call__(self) -> datetime:
        return self.at


def _client(
    *,
    secret: bytes = SECRET,
    max_active: int = 50,
    sources: tuple[str, ...] = (),
    peer: str = "127.0.0.1",
) -> tuple[Client, Installation, Clock, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    clock = Clock()
    s = Installation(
        chat=MemoryWebChat(),
        reminders=MemoryReminders(),
        reminders_max_active=max_active,
        due_secret=secret,
        due_sources=tuple(ip_network(n) for n in sources),
        clock=clock,
        audit=AuditLog(emit=rows.append),
    )
    app = create_app(s, StaticVerifier(TOKENS))
    return Client(app, peer=(peer, 40000)), s, clock, rows


def _create(c: Client, text: str, when: str, key: str, who: dict[str, str] = ANNA) -> Any:
    return c.post(
        "/api/v1/me/reminders",
        headers={**who, "Idempotency-Key": key},
        json={"text": text, "when": when},
    )


def _jobs(s: Installation, at: datetime) -> list[Job]:
    found: list[Job] = []

    async def keep(job: Job) -> bool:
        found.append(job)
        return False

    store = s.reminders
    assert isinstance(store, MemoryReminders)
    asyncio.run(store.fire_due(at, keep))
    return found


def _post_due(
    c: Client,
    job: Job,
    *,
    at: datetime,
    secret: bytes = SECRET,
    wid: str | None = None,
    extra: dict[str, str] | None = None,
) -> Any:
    body = due_event.encode(job)
    headers = due_event.sign(secret, body, now=at.timestamp(), webhook_id=wid or uuid.uuid4().hex)
    return c.post(due_event.PATH, content=body, headers={**headers, **(extra or {})})


def _lines(s: Installation, person: str) -> list[str]:
    return [ln.text for ln in asyncio.run(s.chat.lines(person))]


# --- creation ----------------------------------------------------------------


@pytest.mark.req("FA-24")
def test_the_proposal_shows_the_resolved_moment_and_stores_nothing() -> None:
    c, s, _, rows = _client()
    r = c.post(
        "/api/v1/me/reminders/proposal",
        headers={**ANNA, "Idempotency-Key": "p1", "Accept-Language": "de"},
        json={"text": "Blumen gießen", "when": "morgen um neun"},
    )
    assert r.status_code == 200
    card = r.json()["card"]
    assert card["text"] == "Blumen gießen"
    assert card["due_at"] == "2026-11-21T08:00:00Z"
    assert card["when"].startswith("Samstag, 21.11.2026, 09:00 Uhr")
    assert card["actions"] == ["save", "change", "discard"]
    assert asyncio.run(s.reminders.active("anna")) == []
    assert rows == []


@pytest.mark.req("FA-24", "SE-52")
def test_creating_gives_a_card_with_change_and_cancel_and_one_audit_row() -> None:
    # ASS-13-A1 through the REST surface of the card.
    c, s, _, rows = _client()
    r = _create(c, "Blumen gießen", "morgen um neun", "k1")
    assert r.status_code == 201
    card = r.json()["card"]
    assert card["actions"] == ["change", "cancel"]
    assert card["due_at"] == "2026-11-21T08:00:00Z"
    assert [x.text for x in asyncio.run(s.reminders.active("anna"))] == ["Blumen gießen"]
    assert len(rows) == 1
    assert rows[0]["operation"] == "reminder_create"
    assert rows[0]["effect"] == "write"
    assert rows[0]["sub"] == "anna"
    assert rows[0]["correlation_id"]
    # The row names the operation, never the text.
    assert "Blumen" not in json.dumps(rows)


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    ("when", "code"),
    [("irgendwann", "ASSIST-REMINDER-WHEN"), ("heute um 9 Uhr", "ASSIST-REMINDER-PAST")],
)
def test_a_moment_that_is_unclear_or_past_gives_a_question_and_no_reminder(
    when: str, code: str
) -> None:
    # ASS-13-A2 (no guess), ASS-13-A4 (past).
    c, s, _, rows = _client()
    r = _create(c, "Blumen", when, "k1")
    assert r.status_code == 422
    assert r.json()["code"] == code
    assert r.json()["message"]
    assert asyncio.run(s.reminders.active("anna")) == []
    assert rows == []


@pytest.mark.req("FA-24")
def test_at_the_limit_the_answer_has_the_fixed_notice_and_the_link_to_the_list() -> None:
    # ASS-13-A5: message table row 7 of the module, n from the configured limit.
    c, s, _, _ = _client(max_active=2)
    assert _create(c, "R1", "morgen", "k1").status_code == 201
    assert _create(c, "R2", "morgen", "k2").status_code == 201
    r = c.post(
        "/api/v1/me/reminders",
        headers={**ANNA, "Idempotency-Key": "k3", "Accept-Language": "de"},
        json={"text": "R3", "when": "morgen"},
    )
    assert r.status_code == 409
    assert r.json() == {
        "code": "ASSIST-REMINDER-LIMIT",
        "message": "Sie haben die Höchstzahl von 2 offenen Erinnerungen erreicht. "
        "Es wurde nichts gespeichert.",
        "hint": "Sagen Sie unter ‚Erinnerungen (in Mein Bereich)‘ nicht mehr benötigte ab.",
        "link": "me:reminder",
    }
    assert len(asyncio.run(s.reminders.active("anna"))) == 2  # noqa: PLR2004
    r = _create(c, "R3", "morgen", "k4")
    assert r.json()["message"] == (
        "You have reached the highest number of 2 open reminders. Nothing was saved."
    )
    assert _create(c, "Bens", "morgen", "k1", who=BEN).status_code == 201


@pytest.mark.req("FA-24")
def test_the_default_limit_is_two_hundred_open_reminders() -> None:
    assert rem.MAX_ACTIVE == 200  # noqa: PLR2004
    assert Installation().reminders_max_active == 200  # noqa: PLR2004


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    "body",
    [
        {"text": "x"},
        {"when": "morgen"},
        {"text": "x", "when": "morgen", "owner": "ben"},
        {"text": "x", "when": "morgen", "due_at": "2030-01-01T00:00:00Z"},
        {"text": 3, "when": "morgen"},
        {"text": "x", "when": "m" * 201},
        {"text": "x" * 501, "when": "morgen"},
    ],
)
def test_a_body_with_missing_unknown_or_oversized_fields_is_refused(body: dict[str, Any]) -> None:
    c, s, _, _ = _client()
    r = c.post("/api/v1/me/reminders", headers={**ANNA, "Idempotency-Key": "k"}, json=body)
    assert r.status_code == 422
    assert asyncio.run(s.reminders.active("anna")) == []
    assert asyncio.run(s.reminders.active("ben")) == []


@pytest.mark.req("SE-56")
def test_without_sign_in_nothing_is_created() -> None:
    c, s, _, _ = _client()
    r = c.post(
        "/api/v1/me/reminders",
        headers={"Idempotency-Key": "k"},
        json={"text": "x", "when": "morgen"},
    )
    assert r.status_code == 401
    assert asyncio.run(s.reminders.active("anna")) == []


# --- the due event -------------------------------------------------------------


@pytest.mark.req("FA-61")
def test_a_signed_due_event_shows_the_reminder_in_the_window_of_its_owner() -> None:
    # ASS-14-A1: the line waits in the window until anna signs in.
    c, s, clock, _ = _client()
    assert _create(c, "Blumen gießen", "in 2 Minuten", "k1").status_code == 201
    clock.at = FRIDAY + timedelta(minutes=2, seconds=15)
    [job] = _jobs(s, clock.at)
    r = _post_due(c, job, at=clock.at)
    assert r.status_code == 200
    assert r.json()["code"] == "ASSIST-DUE-DELIVERED"
    assert _lines(s, "anna") == ["Erinnerung: Blumen gießen"]
    assert _lines(s, "ben") == []
    # A second event for the same job: already delivered, no second line.
    r = _post_due(c, job, at=clock.at)
    assert r.status_code == 200
    assert r.json()["code"] == "ASSIST-DUE-DONE"
    assert _lines(s, "anna") == ["Erinnerung: Blumen gießen"]


@pytest.mark.req("FA-61")
def test_a_repeated_webhook_id_is_refused() -> None:
    c, s, clock, _ = _client()
    _create(c, "Blumen", "in 2 Minuten", "k1")
    clock.at = FRIDAY + timedelta(minutes=3)
    [job] = _jobs(s, clock.at)
    assert _post_due(c, job, at=clock.at, wid="w-1").status_code == 200
    r = _post_due(c, job, at=clock.at, wid="w-1")
    assert r.status_code == 409
    assert r.json()["code"] == "ASSIST-DUE-REPLAY"


@pytest.mark.req("FA-61", "SE-56")
@pytest.mark.parametrize("case", ["other-secret", "old", "future", "no-signature"])
def test_an_event_without_a_valid_signature_in_the_window_delivers_nothing(case: str) -> None:
    c, s, clock, _ = _client()
    _create(c, "Blumen", "in 2 Minuten", "k1")
    clock.at = FRIDAY + timedelta(minutes=3)
    [job] = _jobs(s, clock.at)
    if case == "no-signature":
        r = c.post(due_event.PATH, content=due_event.encode(job))
    else:
        secret = b"o" * 32 if case == "other-secret" else SECRET
        shift = {"other-secret": 0, "old": -301, "future": 301}[case]
        r = _post_due(c, job, at=clock.at + timedelta(seconds=shift), secret=secret)
    assert r.status_code == 401
    assert _lines(s, "anna") == []


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"job_id": "a" * 32, "kind": "due"}).encode(),
        json.dumps(
            {"job_id": "a" * 32, "kind": "due", "due_at": "2026-11-20T14:02:00Z", "owner": "ben"}
        ).encode(),
        json.dumps(
            {"job_id": "a" * 32, "kind": "due", "due_at": "2026-11-20T14:02:00Z", "reminder_id": 1}
        ).encode(),
        json.dumps({"job_id": "x", "kind": "due", "due_at": "2026-11-20T14:02:00Z"}).encode(),
        json.dumps({"job_id": "a" * 32, "kind": "mail", "due_at": "2026-11-20T14:02:00Z"}).encode(),
        json.dumps({"job_id": "a" * 32, "kind": "due", "due_at": "morgen"}).encode(),
    ],
)
def test_an_event_that_is_not_exactly_job_kind_and_due_time_is_refused(body: bytes) -> None:
    c, _, clock, _ = _client()
    headers = due_event.sign(SECRET, body, now=clock.at.timestamp(), webhook_id="w")
    r = c.post(due_event.PATH, content=body, headers=headers)
    assert r.status_code == 422
    assert r.json()["code"] == "ASSIST-DUE-EVENT"


@pytest.mark.req("FA-61")
def test_an_oversized_event_is_refused_before_it_is_read() -> None:
    c, _, clock, _ = _client()
    body = b" " * (due_event.BODY_MAX + 1)
    headers = due_event.sign(SECRET, body, now=clock.at.timestamp(), webhook_id="w")
    assert c.post(due_event.PATH, content=body, headers=headers).status_code == 413


@pytest.mark.req("FA-61")
def test_without_the_secret_of_the_due_service_the_route_does_not_exist() -> None:
    c, _, clock, _ = _client(secret=b"")
    job = Job("a" * 32, "due", FRIDAY)
    assert _post_due(c, job, at=clock.at).status_code == 404


@pytest.mark.req("FA-61", "SE-56")
def test_a_session_of_a_person_does_not_open_the_due_route() -> None:
    c, s, clock, _ = _client()
    _create(c, "Blumen", "in 2 Minuten", "k1")
    clock.at = FRIDAY + timedelta(minutes=3)
    [job] = _jobs(s, clock.at)
    r = c.post(due_event.PATH, content=due_event.encode(job), headers=BEN)
    assert r.status_code == 401
    assert _lines(s, "anna") == []


# --- only from the network of the due service (F-ASS-14, W-15) ---------------


@pytest.mark.req("FA-61", "SE-56")
@pytest.mark.parametrize(
    "header",
    [
        {"X-Forwarded-For": "203.0.113.7"},
        {"X-Real-IP": "203.0.113.7"},
        {"X-Forwarded-Host": "assistant.example.org"},
        {"Forwarded": "for=203.0.113.7"},
    ],
)
def test_a_due_event_through_the_proxy_is_refused_even_with_a_valid_signature(
    header: dict[str, str],
) -> None:
    # The public host of the assistant sends every path to assist-api; a call
    # the proxy passed on is not from the timer's network and finds no route.
    c, s, clock, _ = _client()
    _create(c, "Blumen", "in 2 Minuten", "k1")
    clock.at = FRIDAY + timedelta(minutes=3)
    [job] = _jobs(s, clock.at)
    r = _post_due(c, job, at=clock.at, wid="w-proxy", extra=header)
    assert r.status_code == 404
    assert _lines(s, "anna") == []
    # Refused before the body is read: the webhook id is not used up.
    assert _post_due(c, job, at=clock.at, wid="w-proxy").status_code == 200
    assert _lines(s, "anna") == ["Erinnerung: Blumen"]


@pytest.mark.req("FA-61", "SE-56")
def test_with_the_timer_network_set_a_due_event_from_elsewhere_is_refused() -> None:
    c, s, clock, _ = _client(sources=("10.211.44.0/24",), peer="172.20.0.9")
    _create(c, "Blumen", "in 2 Minuten", "k1")
    clock.at = FRIDAY + timedelta(minutes=3)
    [job] = _jobs(s, clock.at)
    assert _post_due(c, job, at=clock.at).status_code == 404
    assert _lines(s, "anna") == []
    inside = Client(c.app, peer=("10.211.44.5", 40000))
    assert _post_due(inside, job, at=clock.at).status_code == 200
    assert _lines(s, "anna") == ["Erinnerung: Blumen"]


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    ("raw", "nets"),
    [
        ("", ()),
        ("10.211.44.0/24", ("10.211.44.0/24",)),
        (" 10.211.44.0/24 , fd00:1::/64 ", ("10.211.44.0/24", "fd00:1::/64")),
    ],
)
def test_the_timer_network_setting_is_read_as_a_list_of_networks(
    raw: str, nets: tuple[str, ...]
) -> None:
    got = reminder_settings({"ASSIST_DUE_SOURCES": raw})
    assert tuple(str(n) for n in got["due_sources"]) == nets


@pytest.mark.req("FA-61")
@pytest.mark.parametrize("raw", ["timer", "10.211.44.0/33", "10.211.44.1/24", ","])
def test_a_timer_network_setting_that_is_not_a_network_stops_the_start(raw: str) -> None:
    with pytest.raises(SystemExit, match="ASSIST_DUE_SOURCES"):
        reminder_settings({"ASSIST_DUE_SOURCES": raw})


# --- the emergency stop (F-ASS-29) ---------------------------------------------


def _due_job(c: Client, s: Installation, clock: Clock, who: dict[str, str] = ANNA) -> Job:
    """The job of a reminder of `who` due in 2 minutes; the clock is moved past it."""
    later = FRIDAY + timedelta(minutes=2, seconds=15)
    known = set(_jobs(s, later))
    clock.at = FRIDAY
    assert _create(c, "Blumen gießen", "in 2 Minuten", uuid.uuid4().hex, who).status_code == 201
    clock.at = later
    [job] = set(_jobs(s, later)) - known
    return job


@pytest.mark.req("FA-73", "FA-61")
def test_an_org_stop_delivers_nothing_and_after_lifting_it_is_caught_up_once_and_late() -> None:
    # ASS-34-A2: no delivery while stopped; after lifting exactly one, marked late.
    c, s, clock, _ = _client()
    job = _due_job(c, s, clock)
    s.stops.set("installation", "*", by="ada")
    r = _post_due(c, job, at=clock.at)
    assert r.status_code == 503
    assert r.json()["code"] == "ASSIST-DUE-STOPPED"
    assert _lines(s, "anna") == []
    # The job stays open for the next round of the timer.
    assert _jobs(s, clock.at) == [job]
    s.stops.lift("installation", "*", by="ada")
    clock.at = FRIDAY + timedelta(minutes=30)
    r = _post_due(c, job, at=clock.at)
    assert r.status_code == 200
    assert r.json()["code"] == "ASSIST-DUE-DELIVERED"
    [line] = _lines(s, "anna")
    assert line.startswith("Erinnerung: Blumen gießen\n")
    assert "20.11.2026, 15:02 Uhr" in line
    assert _post_due(c, job, at=clock.at).json()["code"] == "ASSIST-DUE-DONE"
    assert len(_lines(s, "anna")) == 1


@pytest.mark.req("FA-73")
def test_a_person_stop_holds_only_the_reminders_of_that_person() -> None:
    # ASS-34-A4: anna stopped, ben is served.
    c, s, clock, _ = _client()
    job_anna = _due_job(c, s, clock)
    job_ben = _due_job(c, s, clock, BEN)
    s.stops.set("person", "anna", by="anna")
    r = _post_due(c, job_anna, at=clock.at)
    assert r.status_code == 503
    assert r.json()["code"] == "ASSIST-DUE-STOPPED"
    assert _post_due(c, job_ben, at=clock.at).status_code == 200
    assert _lines(s, "anna") == []
    assert _lines(s, "ben") == ["Erinnerung: Blumen gießen"]


@pytest.mark.req("FA-73")
@pytest.mark.parametrize("stored", ["org", "person", "unreadable"])
def test_stops_kept_in_the_store_or_unreadable_hold_delivery(stored: str) -> None:
    c, s, clock, _ = _client()
    job = _due_job(c, s, clock)
    asked: list[Any] = []

    async def stored_stops(target: Any) -> frozenset[str]:
        asked.append(target)
        if stored == "unreadable":
            raise OSError("assist-db unreachable")
        if stored == "person" and target.person == "anna":
            return frozenset({"person"})
        return frozenset({"installation"}) if stored == "org" else frozenset()

    s.stored_stops = stored_stops
    r = _post_due(c, job, at=clock.at)
    assert r.status_code == 503
    assert r.json()["code"] == "ASSIST-DUE-STOPPED"
    assert _lines(s, "anna") == []
    # The person comes from the job in the store, never from the event.
    assert [t.person for t in asked] == ["anna"]


@pytest.mark.req("FA-61", "SE-52")
def test_a_delivery_writes_one_audit_row_without_the_text() -> None:
    c, s, clock, rows = _client()
    job = _due_job(c, s, clock)
    rows.clear()
    r = _post_due(c, job, at=clock.at)
    assert r.status_code == 200
    [row] = rows
    assert row["operation"] == "reminder_deliver"
    assert row["effect"] == "send"
    assert row["sub"] == "anna"
    assert row["identity_kind"] == "service"
    assert row["service_account"] == "assist-timer"
    assert row["correlation_id"] == r.headers["X-Correlation-Id"]
    assert "Blumen" not in json.dumps(rows)
    # A repeat delivers nothing and writes nothing.
    _post_due(c, job, at=clock.at)
    assert len(rows) == 1
