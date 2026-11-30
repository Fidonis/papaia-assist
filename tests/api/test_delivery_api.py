"""Delivery by preference over assist-api (F-ASS-15; ASS-16, ASS-17, ASS-42).

The due service hands in a job; assist-api reads the person's preference,
holds quiet hours, sends a mail only to the address the identity provider
verified, and writes one audit row per delivery without its text. Opening the
chat window counts as opening the reminder: no fallback follows.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import SETTING_VALUES, Installation
from app.auth.audit import AuditLog
from app.auth.realm import verified_email
from app.channels.web import MemoryWebChat
from app.core import due_event
from app.core.delivery import Delivery, MailSettings, Prefs, parse_prefs
from app.core.reminders import Job, MemoryReminders

from .asgi import Client

SECRET = b"t" * 32
# Friday 20 November 2026, 22:00 in Berlin.
EVENING = datetime(2026, 11, 20, 21, 0, tzinfo=UTC)
TOKENS = {
    "t-anna": Caller(
        "anna", frozenset({"assist-member"}), azp="assist-web", email="anna@example.org"
    ),
    "t-ben": Caller("ben", frozenset({"assist-member"}), azp="assist-web"),
}
ANNA = {"Authorization": "Bearer t-anna"}
BEN = {"Authorization": "Bearer t-ben"}
DAYS = ["mo", "di", "mi", "do", "fr", "sa", "so"]


class Clock:
    def __init__(self) -> None:
        self.at = EVENING - timedelta(hours=1)

    def __call__(self) -> datetime:
        return self.at


class Prefer:
    def __init__(self, **changes: Any) -> None:
        self.doc = {
            "preferred_channel": "chat_window",
            "fallback_channel": "mail",
            "fallback_after": 10,
            "quiet_hours": {"enabled": False, "start": "18:00", "end": "08:00", "days": DAYS},
            "time_zone": "Europe/Berlin",
            **changes,
        }

    async def prefs(self, person: str) -> Prefs:
        del person
        return parse_prefs(self.doc)


class Outbox:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, mail: EmailMessage) -> None:
        self.sent.append(mail)


def _client(prefer: Prefer) -> tuple[Client, Installation, Clock, list[dict[str, Any]], Outbox]:
    rows: list[dict[str, Any]] = []
    clock, outbox = Clock(), Outbox()
    s = Installation(
        chat=MemoryWebChat(),
        reminders=MemoryReminders(),
        due_secret=SECRET,
        clock=clock,
        audit=AuditLog(emit=rows.append),
    )
    s.delivery = Delivery(
        prefs=prefer,
        mailer=outbox,
        addresses=s.addresses,
        mail=MailSettings(
            "Café Müller",
            "noreply@example.org",
            "https://assistant.example.org/chat",
            "https://me.example.org/notifications",
        ),
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, clock, rows, outbox


def _create(c: Client, who: dict[str, str] = ANNA, when: str = "heute um 22 Uhr") -> None:
    r = c.post(
        "/api/v1/me/reminders",
        headers={**who, "Idempotency-Key": uuid.uuid4().hex},
        json={"text": "Rechnung Y prüfen", "when": when},
    )
    assert r.status_code == 201, r.text


def _due(c: Client, s: Installation, at: datetime) -> list[Any]:
    """One round of the due service: each event posted, the job marked on a 2xx."""
    answers: list[Any] = []

    async def post(job: Job) -> bool:
        body = due_event.encode(job)
        headers = due_event.sign(SECRET, body, now=at.timestamp(), webhook_id=uuid.uuid4().hex)
        # The test client runs its own loop; the round waits for it in a thread.
        r = await asyncio.to_thread(c.post, due_event.PATH, content=body, headers=headers)
        answers.append(r)
        return bool(r.status_code < 300)  # noqa: PLR2004

    store = s.reminders
    assert isinstance(store, MemoryReminders)
    asyncio.run(store.fire_due(at, post))
    return answers


def _lines(s: Installation, person: str) -> list[str]:
    return [ln.text for ln in asyncio.run(s.chat.lines(person))]


@pytest.mark.req("FA-07", "SE-52")
def test_a_reminder_due_in_quiet_hours_is_moved_with_one_audit_row_and_nothing_shown() -> None:
    quiet = {"enabled": True, "start": "18:00", "end": "08:00", "days": DAYS}
    c, s, clock, rows, outbox = _client(Prefer(quiet_hours=quiet, fallback_channel="none"))
    _create(c)
    clock.at = EVENING
    rows.clear()
    [r] = _due(c, s, EVENING)
    assert r.status_code == 200 and r.json()["code"] == "ASSIST-DUE-DEFERRED"
    assert _lines(s, "anna") == [] and outbox.sent == []
    [row] = rows
    assert row["operation"] == "reminder_defer" and row["effect"] == "write"
    assert row["object_ref"] == {"type": "person", "id": "anna"}
    morning = datetime(2026, 11, 21, 7, 1, tzinfo=UTC)
    clock.at = morning
    [r] = _due(c, s, morning)
    assert r.json()["code"] == "ASSIST-DUE-DELIVERED"
    assert _lines(s, "anna") == [
        "Erinnerung: Rechnung Y prüfen\nVerspätet zugestellt; fällig war 20.11.2026, 22:00 Uhr."
    ]


@pytest.mark.req("FA-63", "SE-52")
def test_an_unopened_reminder_goes_by_mail_to_the_verified_address_with_its_audit_row() -> None:
    c, s, clock, rows, outbox = _client(Prefer())
    _create(c)
    clock.at = EVENING
    _due(c, s, EVENING)
    assert _lines(s, "anna") == ["Erinnerung: Rechnung Y prüfen"]
    rows.clear()
    later = EVENING + timedelta(minutes=11)
    clock.at = later
    [r] = _due(c, s, later)
    assert r.json()["code"] == "ASSIST-DUE-DELIVERED"
    [mail] = outbox.sent
    assert mail["To"] == "anna@example.org"
    [row] = rows
    assert row["operation"] == "reminder_mail" and row["effect"] == "send"
    assert row["sub"] == "anna" and row["service_account"] == "assist-timer"
    assert row["correlation_id"] == r.headers["X-Correlation-Id"]
    assert "Rechnung" not in json.dumps(rows) and "anna@example.org" not in json.dumps(rows)


@pytest.mark.req("FA-63")
def test_opening_the_chat_window_counts_as_opened_and_no_mail_follows() -> None:
    # ASS-16-A2 over the window.
    c, s, clock, _, outbox = _client(Prefer())
    _create(c)
    clock.at = EVENING
    _due(c, s, EVENING)
    clock.at = EVENING + timedelta(minutes=4)
    assert c.get("/chat/lines", headers=ANNA).status_code == 200
    later = EVENING + timedelta(minutes=11)
    clock.at = later
    [r] = _due(c, s, later)
    assert r.json()["code"] == "ASSIST-DUE-DONE"
    assert outbox.sent == []


@pytest.mark.req("FA-63")
def test_the_window_opens_only_the_delivery_whose_line_it_shows() -> None:
    # A repeating reminder by mail with the chat window as fallback: yesterday's
    # fallback line in the window does not open today's mail delivery.
    c, s, clock, _, outbox = _client(
        Prefer(preferred_channel="mail", fallback_channel="chat_window")
    )
    _create(c, when="jeden Tag um 22 Uhr")
    for at in (EVENING, EVENING + timedelta(minutes=11)):
        clock.at = at
        _due(c, s, at)
    assert _lines(s, "anna") == ["Erinnerung: Rechnung Y prüfen"]
    tomorrow = EVENING + timedelta(days=1)
    clock.at = tomorrow
    _due(c, s, tomorrow)
    assert len(outbox.sent) == 2
    clock.at = tomorrow + timedelta(minutes=3)
    assert c.get("/chat/lines", headers=ANNA).status_code == 200
    later = tomorrow + timedelta(minutes=11)
    clock.at = later
    [r] = _due(c, s, later)
    assert r.json()["code"] == "ASSIST-DUE-DELIVERED"
    assert _lines(s, "anna") == ["Erinnerung: Rechnung Y prüfen"] * 2


@pytest.mark.req("FA-63")
def test_without_a_verified_address_no_mail_goes_out_and_the_window_keeps_it() -> None:
    c, s, clock, _, outbox = _client(
        Prefer(preferred_channel="mail", fallback_channel="chat_window")
    )
    _create(c, BEN)
    clock.at = EVENING
    _due(c, s, EVENING)
    assert outbox.sent == []
    assert _lines(s, "ben") == ["Erinnerung: Rechnung Y prüfen"]


@pytest.mark.parametrize(
    ("claims", "found"),
    [
        ({"email": "anna@example.org", "email_verified": True}, "anna@example.org"),
        ({"email": "anna@example.org", "email_verified": False}, ""),
        ({"email": "anna@example.org", "email_verified": "true"}, ""),
        ({"email": "anna@example.org"}, ""),
        ({"email": "anna@example.org\r\nBcc: x@y.z", "email_verified": True}, ""),
        ({"email": "a" * 250 + "@example.org", "email_verified": True}, ""),
    ],
)
def test_only_an_address_the_identity_provider_verified_is_taken(
    claims: dict[str, object], found: str
) -> None:
    assert verified_email(claims) == found


@pytest.mark.req("FA-63")
def test_the_assistant_has_no_channel_setting_of_its_own() -> None:
    # ASS-16-A4: the preference lives in My area only; no `contact` anywhere.
    c, *_ = _client(Prefer())
    assert "contact" not in SETTING_VALUES
    r = c.get("/api/v1/me/personal-settings", headers=ANNA)
    assert r.status_code == 200 and '"contact"' not in r.text
    r = c.patch(
        "/api/v1/me/settings",
        headers={**ANNA, "Idempotency-Key": "s1"},
        json={"contact": "mail"},
    )
    assert r.status_code == 422
