"""Delivery by preference on assist-db (F-ASS-15; ASS-16-A1..A3, ASS-17-A1).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from guarantee.test_db_live import HOST, PORT, _as, run

from app.core.delivery import Delivery, MailSettings, MemoryAddresses, Prefs, Ref, parse_prefs
from app.core.reminders import Card, Due, Job, create, deliver
from app.db.reminders import DbReminders, DbTimerJobs
from app.db.web_chat import DbWebChat

pytestmark = pytest.mark.live

BERLIN = ZoneInfo("Europe/Berlin")
DAYS = ["mo", "di", "mi", "do", "fr", "sa", "so"]
DOC = Ref("paperless", "document", "4711")


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


async def _free(owner: str) -> bool:
    del owner
    return False


class Prefer:
    def __init__(self, quiet: bool) -> None:
        self.quiet = quiet

    async def prefs(self, person: str) -> Prefs:
        del person
        # Quiet the whole day except the hour after the due time, or never.
        start, end = ("00:00", "23:59") if self.quiet else ("03:00", "03:01")
        return parse_prefs(
            {
                "preferred_channel": "chat_window",
                "fallback_channel": "mail",
                "fallback_after": 10,
                "quiet_hours": {"enabled": True, "start": start, "end": end, "days": DAYS},
                "time_zone": "Europe/Berlin",
            }
        )


class Outbox:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, mail: EmailMessage) -> None:
        self.sent.append(mail)


def _delivery(outbox: Outbox, *, quiet: bool = False) -> Delivery:
    return Delivery(
        prefs=Prefer(quiet),
        mailer=outbox,
        addresses=MemoryAddresses({"anna": "anna@example.org"}),
        mail=MailSettings(
            "papAIa", "noreply@example.org", "https://a.example.org/chat", "https://m.example.org/n"
        ),
    )


async def _tick(store: DbReminders, delivery: Delivery, at: datetime, db: str) -> list[str]:
    chat = DbWebChat(_dsn(db, "assist_api"))
    out: list[str] = []

    async def send(job: Job) -> bool:
        outcome = await deliver(store, chat, job, now=at, stopped=_free, delivery=delivery)
        out.append(outcome)
        return outcome not in ("early", "stopped")

    await DbTimerJobs(_dsn(db, "assist_timer")).fire_due(at, send)
    return out


@pytest.mark.req("FA-63", "FA-41")
def test_an_unopened_reminder_gets_one_fallback_mail_and_keeps_only_its_reference() -> None:
    async def body(db: str) -> None:
        store, outbox = DbReminders(_dsn(db, "assist_api")), Outbox()
        now = datetime.now(UTC)
        card = await create(
            store, "anna", "Rechnung Y prüfen", "in 2 Minuten", now=now, zone=BERLIN, refs=(DOC,)
        )
        assert isinstance(card, Card)
        # ASS-17-A1: only the reference is kept, as three parts.
        con = await _as(db, "assist_owner")
        try:
            await con.execute("SELECT set_config('assist.principal', 'anna', false)")
            raw = await con.fetchval("SELECT refs FROM assist.reminders")
        finally:
            await con.close()
        assert json.loads(raw) == [DOC.to_json()]
        delivery = _delivery(outbox)
        due = card.due_at
        assert await _tick(store, delivery, due + timedelta(seconds=5), db) == ["delivered"]
        assert await _tick(store, delivery, due + timedelta(minutes=11), db) == ["delivered"]
        assert len(outbox.sent) == 1
        assert await _tick(store, delivery, due + timedelta(hours=1), db) == []
        [r] = await store.listing("anna")
        assert r.state == "zugestellt" and r.channel == "mail" and r.refs == (DOC,)

    run(body)


@pytest.mark.req("FA-63")
def test_a_reminder_opened_in_time_gets_no_fallback() -> None:
    async def body(db: str) -> None:
        store, outbox = DbReminders(_dsn(db, "assist_api")), Outbox()
        card = await create(
            store, "anna", "Blumen", "in 2 Minuten", now=datetime.now(UTC), zone=BERLIN
        )
        assert isinstance(card, Card)
        delivery = _delivery(outbox)
        await _tick(store, delivery, card.due_at + timedelta(seconds=5), db)
        # A line of an earlier due time opens nothing; the line of this one does.
        earlier = card.due_at - timedelta(days=1)
        await store.opened("anna", {card.id: earlier}, card.due_at + timedelta(minutes=1))
        [r] = await store.listing("anna")
        assert r.opened_at is None
        await store.opened("anna", {card.id: card.due_at}, card.due_at + timedelta(minutes=2))
        [r] = await store.listing("anna")
        assert r.opened_at is not None
        assert await _tick(store, delivery, card.due_at + timedelta(minutes=11), db) == ["settled"]
        assert outbox.sent == []

    run(body)


@pytest.mark.req("FA-07")
def test_quiet_hours_move_the_job_and_it_delivers_once_with_the_original_due_time() -> None:
    async def body(db: str) -> None:
        store, outbox = DbReminders(_dsn(db, "assist_api")), Outbox()
        card = await create(
            store, "anna", "Blumen", "in 2 Minuten", now=datetime.now(UTC), zone=BERLIN
        )
        assert isinstance(card, Card)
        at = card.due_at + timedelta(seconds=5)
        assert await _tick(store, _delivery(outbox, quiet=True), at, db) == ["deferred"]
        con = await _as(db, "assist_owner")
        try:
            rows = await con.fetch(
                "SELECT kind, serves, fired_at FROM assist.timer_jobs ORDER BY due_at"
            )
        finally:
            await con.close()
        assert [(r["kind"], r["serves"], r["fired_at"] is None) for r in rows] == [
            ("due", None, False),
            ("due", card.due_at, True),
        ]
        later = card.due_at + timedelta(days=1)
        chat = DbWebChat(_dsn(db, "assist_api"))
        assert await _tick(store, _delivery(outbox), later, db) == ["delivered"]
        [line] = await chat.lines("anna")
        assert "Verspätet zugestellt" in line.text
        # Not opened: the fallback mail follows once, then nothing more.
        assert await _tick(store, _delivery(outbox), later + timedelta(hours=1), db) == [
            "delivered"
        ]
        assert len(outbox.sent) == 1
        assert await _tick(store, _delivery(outbox), later + timedelta(hours=2), db) == []

    run(body)


class _LosesTheFirstRecord(DbReminders):
    """Recording a mail delivery fails once, after the relay took the mail."""

    failures = 1

    async def delivered(self, due: Due, **kw: Any) -> None:
        if self.failures and kw.get("channel") == "mail":
            self.failures -= 1
            raise RuntimeError("database gone")
        await super().delivered(due, **kw)


@pytest.mark.req("FA-63")
def test_a_mail_goes_out_once_when_recording_the_delivery_failed_after_the_relay() -> None:
    async def body(db: str) -> None:
        store, outbox = _LosesTheFirstRecord(_dsn(db, "assist_api")), Outbox()
        card = await create(
            store, "anna", "Blumen", "in 2 Minuten", now=datetime.now(UTC), zone=BERLIN
        )
        assert isinstance(card, Card)
        delivery = _delivery(outbox)
        await _tick(store, delivery, card.due_at + timedelta(seconds=5), db)
        with pytest.raises(RuntimeError):
            await _tick(store, delivery, card.due_at + timedelta(minutes=11), db)
        assert len(outbox.sent) == 1
        assert await _tick(store, delivery, card.due_at + timedelta(minutes=12), db) == [
            "delivered"
        ]
        assert len(outbox.sent) == 1
        [r] = await store.listing("anna")
        # The claim before the send is not a delivery of its own.
        assert r.channel == "mail"

    run(body)


@pytest.mark.req("FA-63")
def test_a_mail_the_relay_refused_may_go_again_and_one_that_went_may_not() -> None:
    async def body(db: str) -> None:
        store = DbReminders(_dsn(db, "assist_api"))
        card = await create(
            store, "anna", "Blumen", "in 2 Minuten", now=datetime.now(UTC), zone=BERLIN
        )
        assert isinstance(card, Card)
        due = Due(card.id, "anna", "Blumen", card.due_at, "Europe/Berlin", late=False)
        now = card.due_at
        assert await store.mail_claim(due, now) is True
        assert await store.mail_claim(due, now) is False
        await store.mail_failed(due)
        assert await store.mail_claim(due, now) is True
        # Ben's row rule hides Anna's claim from him: he cannot free it.
        await store.mail_failed(replace(due, owner="ben"))
        assert await store.mail_claim(due, now) is False
        [r] = await store.listing("anna")
        assert r.delivered_at is None

    run(body)
