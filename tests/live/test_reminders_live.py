"""Reminders and the due service on assist-db (ASS-14-A2, A3, A5; AR-10, FA-61).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import asyncpg
import pytest
from guarantee.test_db_live import HOST, PORT, _as, run

from app.core.reminders import Card, Job, ReminderError, act, create, deliver
from app.db.reminders import DbReminders, DbTimerJobs
from app.db.web_chat import DbWebChat

pytestmark = pytest.mark.live

BERLIN = ZoneInfo("Europe/Berlin")


async def _free(owner: str) -> bool:
    """No stop holds; the stops themselves: tests/api/test_reminders_api.py."""
    return False


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


async def _due_soon(store: DbReminders, owner: str, text: str) -> datetime:
    now = datetime.now(UTC)
    card = await create(store, owner, text, "in 2 Minuten", now=now, zone=BERLIN)
    assert isinstance(card, Card)
    return card.due_at


@pytest.mark.req("FA-61")
def test_two_timers_at_once_deliver_each_of_twenty_reminders_once() -> None:
    # ASS-14-A3: FOR UPDATE SKIP LOCKED, two connections of the timer role.
    async def body(db: str) -> None:
        store, chat = DbReminders(_dsn(db, "assist_api")), DbWebChat(_dsn(db, "assist_api"))
        due = [await _due_soon(store, f"p{i % 4}", f"R{i}") for i in range(20)]
        at = max(due) + timedelta(seconds=1)
        sent: list[str] = []

        async def send(job: Job) -> bool:
            sent.append(job.job_id)
            await asyncio.sleep(0.01)
            return await deliver(store, chat, job, stopped=_free, now=at) != "early"

        one, two = DbTimerJobs(_dsn(db, "assist_timer")), DbTimerJobs(_dsn(db, "assist_timer"))
        counts = await asyncio.gather(one.fire_due(at, send), two.fire_due(at, send))
        assert sum(counts) == 20  # noqa: PLR2004
        assert len(sent) == len(set(sent)) == 20  # noqa: PLR2004
        lines = [ln for p in range(4) for ln in await chat.lines(f"p{p}")]
        assert len(lines) == 20  # noqa: PLR2004

    run(body)


@pytest.mark.req("FA-61")
def test_restart_during_the_due_window_delivers_once_and_late() -> None:
    # ASS-14-A2: the timer's transaction dies with the line already shown.
    async def body(db: str) -> None:
        store, chat = DbReminders(_dsn(db, "assist_api")), DbWebChat(_dsn(db, "assist_api"))
        due = await _due_soon(store, "anna", "Blumen gießen")
        first = due + timedelta(seconds=10)

        class CrashError(Exception):
            pass

        async def crash(job: Job) -> bool:
            await deliver(store, chat, job, stopped=_free, now=first)
            raise CrashError

        with pytest.raises(CrashError):
            await DbTimerJobs(_dsn(db, "assist_timer")).fire_due(first, crash)
        again = due + timedelta(minutes=5)

        async def send(job: Job) -> bool:
            return await deliver(store, chat, job, stopped=_free, now=again) != "early"

        restarted = DbTimerJobs(_dsn(db, "assist_timer"))
        assert await restarted.fire_due(again, send) == 1
        assert await restarted.fire_due(again, send) == 0
        assert [ln.text for ln in await chat.lines("anna")] == ["Erinnerung: Blumen gießen"]

    run(body)


@pytest.mark.req("AR-10", "FA-61")
def test_the_timer_role_reads_no_text_and_no_owner() -> None:
    # ASS-14-A5
    async def body(db: str) -> None:
        await _due_soon(DbReminders(_dsn(db, "assist_api")), "anna", "MARKE-R-A")
        con = await _as(db, "assist_timer")
        try:
            for sql in (
                "SELECT * FROM assist.reminders",
                "SELECT * FROM assist.memory_entries",
                "SELECT * FROM assist.web_chat_lines",
                "SELECT * FROM assist.reminder_deliveries",
                "SELECT reminder_id FROM assist.timer_jobs",
                "SELECT owner FROM assist.timer_jobs",
            ):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await con.fetch(sql)
            rows = await con.fetch("SELECT job_id, kind, due_at, fired_at FROM assist.timer_jobs")
            assert len(rows) == 1
            assert "MARKE" not in str([dict(r) for r in rows])
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await con.execute("UPDATE assist.timer_jobs SET due_at = now()")
        finally:
            await con.close()

    run(body)


@pytest.mark.req("AR-10")
def test_ben_sees_none_of_annas_reminders() -> None:
    async def body(db: str) -> None:
        store = DbReminders(_dsn(db, "assist_api"))
        await _due_soon(store, "anna", "MARKE-R-A")
        assert [r.text for r in await store.active("anna")] == ["MARKE-R-A"]
        assert await store.active("ben") == []
        con = await _as(db, "assist_api")
        try:
            assert list(await con.fetch("SELECT * FROM assist.reminders")) == []
        finally:
            await con.close()

    run(body)


@pytest.mark.req("FA-61")
def test_a_webhook_id_is_kept_in_the_database() -> None:
    async def body(db: str) -> None:
        now = datetime.now(UTC)
        assert await DbReminders(_dsn(db, "assist_api")).seen("w1", now) is False
        # A new process of assist-api knows it still.
        assert await DbReminders(_dsn(db, "assist_api")).seen("w1", now) is True

    run(body)


# --- managing reminders (ASS-18, ASS-20; migration 0021) ---------------------------


async def _round(store: DbReminders, chat: DbWebChat, timer: DbTimerJobs, at: datetime) -> int:
    async def send(job: Job) -> bool:
        return await deliver(store, chat, job, stopped=_free, now=at) != "early"

    return await timer.fire_due(at, send)


@pytest.mark.req("FA-61")
def test_change_cancel_snooze_restore_and_retention_on_the_database() -> None:
    # ASS-18-A1 to A4 on assist-db: jobs follow every action, nothing at an old time.
    async def body(db: str) -> None:
        store, chat = DbReminders(_dsn(db, "assist_api")), DbWebChat(_dsn(db, "assist_api"))
        timer = DbTimerJobs(_dsn(db, "assist_timer"))
        now = datetime.now(UTC)
        first = await create(store, "anna", "Blumen gießen", "in 2 Minuten", now=now, zone=BERLIN)
        other = await create(store, "anna", "Müll", "in 3 Minuten", now=now, zone=BERLIN)
        assert isinstance(first, Card) and isinstance(other, Card)
        moved = await act(
            store, "anna", first.id, "change", version=1, now=now, when="in 10 Minuten"
        )
        assert moved.version == 2  # noqa: PLR2004
        cancelled = await act(store, "anna", other.id, "cancel", version=1, now=now)
        assert cancelled.state == "abgesagt"
        with pytest.raises(ReminderError):
            await act(store, "anna", first.id, "cancel", version=1, now=now)
        assert await store.get("ben", first.id) is None
        # At the old times: nothing.
        assert await _round(store, chat, timer, now + timedelta(minutes=4)) == 0
        assert await chat.lines("anna") == []
        # At the new time: one line, listed with delivery time and channel.
        at = moved.due_at + timedelta(seconds=5)
        assert await _round(store, chat, timer, at) == 1
        listed = {r.text: r for r in await store.listing("anna")}
        assert listed["Blumen gießen"].state == "zugestellt"
        assert listed["Blumen gießen"].channel == "chat"
        assert listed["Blumen gießen"].delivered_at == at
        assert listed["Müll"].state == "abgesagt"
        # Again in an hour: exactly one more delivery.
        snoozed = await act(store, "anna", first.id, "snooze", version=3, now=at)
        assert await _round(store, chat, timer, at + timedelta(minutes=30)) == 0
        assert await _round(store, chat, timer, snoozed.due_at + timedelta(seconds=1)) == 1
        assert await _round(store, chat, timer, snoozed.due_at + timedelta(hours=2)) == 0
        assert len(await chat.lines("anna")) == 2  # noqa: PLR2004
        # Restored, then cancelled again: after the period the retention job deletes it.
        restored = await act(store, "anna", other.id, "restore", version=2, now=at)
        assert restored.state == "geplant"
        again = await act(store, "anna", other.id, "cancel", version=3, now=at, keep_days=1)
        assert again.state == "abgesagt"
        await _round(store, chat, timer, at + timedelta(days=1, minutes=1))
        assert await store.get("anna", other.id) is None
        assert await store.delete("anna", first.id) is True
        assert await store.listing("anna") == []

    run(body)


@pytest.mark.req("FA-61")
def test_a_weekly_reminder_is_delivered_each_week_and_not_after_cancelling() -> None:
    # ASS-20-A1 on assist-db.
    async def body(db: str) -> None:
        store, chat = DbReminders(_dsn(db, "assist_api")), DbWebChat(_dsn(db, "assist_api"))
        timer = DbTimerJobs(_dsn(db, "assist_timer"))
        now = datetime.now(UTC)
        card = await create(store, "anna", "Wochenplan", "jeden Montag um 8", now=now, zone=BERLIN)
        assert isinstance(card, Card)
        assert card.recurrence == "weekly:mo"
        due = card.due_at
        for _ in range(3):
            assert await _round(store, chat, timer, due + timedelta(seconds=5)) == 1
            planned = await store.get("anna", card.id)
            assert planned is not None
            due = planned.due_at
        assert len(await chat.lines("anna")) == 3  # noqa: PLR2004
        r = await store.get("anna", card.id)
        assert r is not None
        await act(store, "anna", card.id, "cancel", version=r.version, now=now, keep_days=1)
        assert await _round(store, chat, timer, due + timedelta(days=8)) == 1  # retention only
        assert len(await chat.lines("anna")) == 3  # noqa: PLR2004

    run(body)


@pytest.mark.req("FA-61")
def test_a_rule_on_an_occasion_delivers_once_per_document_and_holds_on_the_database() -> None:
    # ASS-15-A1, A2, A3, A5 on assist-db: rows of the owner, the timer role reads none.
    from app.core import occasions as occ  # noqa: PLC0415
    from app.core.occasions import Event, Occasion, OccasionCard, OccasionHeldError  # noqa: PLC0415

    names = {"correspondent": {17: "Lieferant Y"}, "document_type": {}, "tag": {}}

    class Archive:
        held = False

        async def search(self, person: str, occasion: Occasion) -> list[Event]:
            if self.held:
                raise OccasionHeldError
            at = occasion.watermark + timedelta(seconds=1)
            return [Event(occasion.catalog_id, "42", at, "m1")] if person == "anna" else []

        async def visible(self, person: str, event: Event) -> bool:
            return person == "anna"

    async def body(db: str) -> None:
        store, chat = DbReminders(_dsn(db, "assist_api")), DbWebChat(_dsn(db, "assist_api"))
        timer, archive = DbTimerJobs(_dsn(db, "assist_timer")), Archive()
        now = datetime.now(UTC)
        cards = []
        for owner, mode in (("anna", "wiederkehrend"), ("ben", "einmalig")):
            card = occ.propose(
                "Rechnung",
                {"correspondent_id": 17},
                mode,
                names,
                catalog_id="mcp-paperless",
                lang="de",
            )
            assert isinstance(card, OccasionCard)
            cards.append(await occ.create(store, owner, card, now=now, zone=BERLIN))

        async def check(at: datetime) -> int:
            async def send(job: Job) -> bool:
                return await occ.check(store, archive, chat, job, now=at, stopped=_free) != "early"

            return await timer.fire_due(at, send)

        for i in range(1, 4):
            assert await check(now + i * timedelta(seconds=occ.CHECK_S + 1)) == 2  # noqa: PLR2004
        assert len(await chat.lines("anna")) == 1
        assert await chat.lines("ben") == []
        assert await store.seen_resource("anna", cards[0].id, "42")
        assert not await store.seen_resource("ben", cards[0].id, "42")
        archive.held = True
        await check(now + 4 * timedelta(seconds=occ.CHECK_S + 1))
        held = await store.get("anna", cards[0].id)
        assert held is not None and held.state == "angehalten"
        assert len(await chat.lines("anna")) == 2  # noqa: PLR2004
        con = await asyncpg.connect(_dsn(db, "assist_timer"))
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await con.fetch("SELECT * FROM assist.occasions")
        finally:
            await con.close()

    run(body)
