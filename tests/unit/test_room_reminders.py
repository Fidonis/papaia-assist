"""Room reminders (F-ASS-16, ASS-27; d&a 2.7 and 2.9; ADR 0058).

At its due time a room reminder gives exactly one line in the room, and each
member one notice by her own preference and quiet hours. Membership is checked
at every delivery: a former member receives nothing. A source is linked in the
room only when every member may open it; otherwise the line says that something
was left out. Any member may cancel; the room shows who did.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any

import pytest

from app.channels.web import MemoryWebChat
from app.core.delivery import (
    MAIL,
    NONE,
    Delivery,
    MailError,
    MailSettings,
    MemoryAddresses,
    Prefs,
    Quiet,
    Ref,
)
from app.core.group_rooms import GroupRooms, MemoryRoomStore, RoomError
from app.core.reminders import Job
from app.core.room_reminders import (
    LEFT_OUT,
    ROOM_DUE,
    ROOM_NOTICE,
    MemoryRoomReminders,
    RoomDue,
    RoomReminders,
    deliver_room,
)

D_AB = Ref("paperless", "document", "d-ab")
START = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)
DUE = START + timedelta(hours=2)


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


class Clock:
    def __init__(self) -> None:
        self.now = START.timestamp()

    def __call__(self) -> float:
        return self.now


class Sources:
    """D-ab is open to anna and ben only; its title never leaves the archive."""

    async def link(self, person: str, ref: Ref) -> str | None:
        return "https://archive.example.org/d-ab" if person in {"anna", "ben"} else None


class PrefsByPerson:
    """ben has quiet hours the whole day; everyone else the chat window."""

    async def prefs(self, person: str) -> Prefs:
        if person == "ben":
            from datetime import time  # noqa: PLC0415

            return Prefs(quiet=Quiet(time(0, 0), time(23, 59), frozenset(range(7))))
        return Prefs()


class Setup:
    def __init__(self) -> None:
        self.clock = Clock()
        self.rooms = GroupRooms(MemoryRoomStore(), clock=self.clock)
        self.store = MemoryRoomReminders(self.rooms)
        self.reminders = RoomReminders(self.rooms, self.store, clock=self.clock, lang="en")
        self.chat = MemoryWebChat()
        self.delivery = Delivery(prefs=PrefsByPerson(), refs=Sources())

    async def room(self, *people: str) -> str:
        room = await self.rooms.create("anna", "Anna", "Projekt Nord")
        for p in people:
            await self.rooms.add(room.id, "anna", p, p.title())
        return room.id

    async def fire(self, kind: str, at: datetime, *, stopped: bool = False) -> list[str]:
        async def held(person: str) -> bool:
            del person
            return stopped

        out: list[str] = []
        for jid, j in list(self.store.jobs.items()):
            if j.kind == kind and not j.fired and j.due_at <= at:
                out.append(
                    await deliver_room(
                        self.rooms,
                        self.store,
                        self.chat,
                        Job(jid, kind, j.due_at),
                        now=at,
                        stopped=held,
                        delivery=self.delivery,
                        lang="en",
                    )
                )
                if kind == ROOM_NOTICE:
                    j.fired = True
        return out

    async def room_lines(self, rid: str, viewer: str = "anna") -> list[str]:
        return [ln.text for ln in await self.rooms.view(rid, viewer) if ln.sender == "assistant"]

    async def notices(self, person: str) -> list[str]:
        return [ln.text for ln in await self.chat.lines(person)]


@pytest.mark.req("FA-61", "NF-05")
def test_one_line_in_the_room_and_a_notice_per_member_by_her_own_preference() -> None:
    async def go() -> None:
        s = Setup()
        rid = await s.room("ben")
        await s.reminders.plan(rid, "anna", "Abnahme vorbereiten", DUE, tz="Europe/Berlin")
        assert await s.fire(ROOM_DUE, DUE) == ["delivered"]
        # A repeat of the due event changes nothing.
        job = next(iter(s.store.jobs))
        again = await deliver_room(
            s.rooms, s.store, s.chat, Job(job, ROOM_DUE, DUE), now=DUE, stopped=_never
        )
        assert again == "settled"
        assert await s.room_lines(rid) == ["Room reminder: Abnahme vorbereiten"]
        assert await s.room_lines(rid, "ben") == ["Room reminder: Abnahme vorbereiten"]
        assert await s.notices("anna") == ["Room reminder in Projekt Nord: Abnahme vorbereiten"]
        # ben's quiet hours: his notice waits for their end.
        assert await s.notices("ben") == []
        [waiting] = [j for j in s.store.jobs.values() if j.kind == ROOM_NOTICE]
        assert waiting.person == "ben"
        assert await s.fire(ROOM_NOTICE, waiting.due_at) == ["delivered"]
        [notice] = await s.notices("ben")
        assert notice.startswith("Room reminder in Projekt Nord: Abnahme vorbereiten")
        assert "late" in notice

    run(go())


async def _never(person: str) -> bool:
    del person
    return False


@pytest.mark.req("FA-61", "NF-05", "AR-10")
def test_a_former_member_receives_no_room_reminder() -> None:
    async def go() -> None:
        s = Setup()
        rid = await s.room("ben", "cem")
        await s.reminders.plan(rid, "anna", "Abnahme vorbereiten", DUE, tz="Europe/Berlin")
        await s.rooms.remove(rid, "cem", "cem")
        await s.fire(ROOM_DUE, DUE)
        assert await s.notices("cem") == []
        # ben leaves while his notice waits for the end of his quiet hours.
        [waiting] = [j for j in s.store.jobs.values() if j.kind == ROOM_NOTICE]
        await s.rooms.remove(rid, "ben", "ben")
        assert await s.fire(ROOM_NOTICE, waiting.due_at) == ["settled"]
        assert await s.notices("ben") == []
        assert await s.notices("anna") != []

    run(go())


@pytest.mark.req("FA-61", "SE-11", "NF-05")
def test_a_source_not_every_member_may_open_is_left_out_of_the_room_line() -> None:
    async def go() -> None:
        s = Setup()
        rid = await s.room("ben")
        await s.reminders.plan(rid, "anna", "Angebot prüfen", DUE, tz="Europe/Berlin", refs=(D_AB,))
        await s.rooms.add(rid, "anna", "cem", "Cem")
        await s.fire(ROOM_DUE, DUE)
        [line] = await s.room_lines(rid, "cem")
        assert line == f"Room reminder: Angebot prüfen\n{LEFT_OUT}"
        assert "d-ab" not in line
        [for_anna] = await s.notices("anna")
        assert "https://archive.example.org/d-ab" in for_anna
        [for_cem] = await s.notices("cem")
        assert "d-ab" not in for_cem

    run(go())


@pytest.mark.req("FA-61")
def test_without_cem_the_source_is_linked_for_the_room() -> None:
    async def go() -> None:
        s = Setup()
        rid = await s.room("ben")
        await s.reminders.plan(rid, "anna", "Angebot prüfen", DUE, tz="Europe/Berlin", refs=(D_AB,))
        await s.fire(ROOM_DUE, DUE)
        [line] = await s.room_lines(rid)
        assert "Linked source: https://archive.example.org/d-ab" in line
        assert LEFT_OUT not in line

    run(go())


@pytest.mark.req("FA-61", "FA-52")
def test_a_member_cancels_and_the_room_says_who() -> None:
    async def go() -> None:
        s = Setup()
        rid = await s.room("ben")
        r = await s.reminders.plan(rid, "anna", "Abnahme vorbereiten", DUE, tz="Europe/Berlin")
        done = await s.reminders.cancel(rid, "ben", r.id)
        assert (done.state, done.changed_by) == ("abgesagt", "ben")
        assert await s.fire(ROOM_DUE, DUE) == []
        assert await s.room_lines(rid) == ["Ben cancelled the room reminder: Abnahme vorbereiten"]
        assert await s.notices("anna") == []
        with pytest.raises(RoomError) as twice:
            await s.reminders.cancel(rid, "anna", r.id)
        assert twice.value.code == "ASSIST-ROOM-REMINDER-UNKNOWN"
        [listed] = await s.reminders.listing(rid, "anna")
        assert listed.state == "abgesagt"

    run(go())


@pytest.mark.req("FA-61", "AR-10")
def test_only_members_plan_list_and_cancel_and_input_is_checked() -> None:
    async def go() -> None:
        s = Setup()
        rid = await s.room("ben")
        r = await s.reminders.plan(rid, "anna", "Abnahme", DUE, tz="Europe/Berlin")
        for call in (
            s.reminders.plan(rid, "cem", "x", DUE, tz="Europe/Berlin"),
            s.reminders.listing(rid, "cem"),
            s.reminders.cancel(rid, "cem", r.id),
        ):
            with pytest.raises(RoomError) as gone:
                await call
            assert gone.value.code == "ASSIST-ROOM-UNKNOWN"
        for text, at, code in (
            ("", DUE, "ASSIST-ROOM-REMINDER-TEXT"),
            ("x" * 501, DUE, "ASSIST-ROOM-REMINDER-TEXT"),
            ("x", START, "ASSIST-ROOM-REMINDER-TIME"),
            ("x", START + timedelta(days=400), "ASSIST-ROOM-REMINDER-TIME"),
            ("x", DUE.replace(tzinfo=None), "ASSIST-ROOM-REMINDER-TIME"),
        ):
            with pytest.raises(RoomError) as refused:
                await s.reminders.plan(rid, "anna", text, at, tz="Europe/Berlin")
            assert refused.value.code == code

    run(go())


@pytest.mark.req("FA-61")
def test_a_stop_holds_the_room_reminder_and_an_early_event_waits() -> None:
    async def go() -> None:
        s = Setup()
        rid = await s.room("ben")
        await s.reminders.plan(rid, "anna", "Abnahme", DUE, tz="Europe/Berlin")
        assert await s.fire(ROOM_DUE, DUE, stopped=True) == ["stopped"]
        job = next(iter(s.store.jobs))
        early = await deliver_room(
            s.rooms,
            s.store,
            s.chat,
            Job(job, ROOM_DUE, DUE),
            now=DUE - timedelta(minutes=5),
            stopped=_never,
        )
        assert early == "early"
        assert await s.room_lines(rid) == []

    run(go())


class FlakyMailer:
    """Refuses the first mail, takes the next ones."""

    def __init__(self, failures: int = 1) -> None:
        self.failures = failures
        self.sent: list[EmailMessage] = []

    async def send(self, mail: EmailMessage) -> None:
        if self.failures:
            self.failures -= 1
            raise MailError("relay away")
        self.sent.append(mail)


class MailOnly:
    async def prefs(self, person: str) -> Prefs:
        del person
        return Prefs(preferred=MAIL, fallback=NONE)


MAIL_SETTINGS = MailSettings(
    sender_name="Assistant",
    sender_address="noreply@example.org",
    chat_url="https://assistant.example.org/chat",
    notifications_url="https://me.example.org/notifications",
)


@pytest.mark.req("FA-61", "NF-05")
def test_a_failed_mail_frees_its_claim_and_an_undelivered_notice_is_reported() -> None:
    async def go() -> None:
        s = Setup()
        mailer = FlakyMailer()
        s.delivery = Delivery(
            prefs=MailOnly(),
            mailer=mailer,
            addresses=MemoryAddresses({"anna": "anna@example.org", "ben": "ben@example.org"}),
            mail=MAIL_SETTINGS,
        )
        rid = await s.room("ben")
        r = await s.reminders.plan(rid, "anna", "Abnahme", DUE, tz="Europe/Berlin")
        missed: list[str] = []
        [job] = list(s.store.jobs)
        out = await deliver_room(
            s.rooms,
            s.store,
            s.chat,
            Job(job, ROOM_DUE, DUE),
            now=DUE,
            stopped=_never,
            delivery=s.delivery,
            undelivered=missed.append,
        )
        assert out == "delivered"
        # The relay refused anna's mail (the first): reported, and its claim is free again.
        assert missed == ["anna"] and len(mailer.sent) == 1
        assert len(s.store.claimed) == 1
        assert await s.store.due(job) is None  # the reminder's own job is used
        # A later notice for anna goes out by mail once: the claim did not block it.
        await s.store.notice_later(RoomDue(r, "Projekt Nord", frozenset(), ROOM_DUE), "anna", DUE)
        notice = next(k for k, j in s.store.jobs.items() if j.kind == ROOM_NOTICE)
        again = await deliver_room(
            s.rooms,
            s.store,
            s.chat,
            Job(notice, ROOM_NOTICE, DUE),
            now=DUE,
            stopped=_never,
            delivery=s.delivery,
            undelivered=missed.append,
        )
        assert again == "delivered" and len(mailer.sent) == 2 and missed == ["anna"]

    run(go())


@pytest.mark.req("FA-61")
def test_a_call_the_text_was_written_after_gives_no_notice_in_a_room() -> None:
    call = Ref("flow-use", "find_workflows", "flow-use.find_workflows.1")

    async def go() -> None:
        s = Setup()
        rid = await s.room("ben")
        await s.reminders.plan(rid, "anna", "Angebot prüfen", DUE, tz="Europe/Berlin", refs=(call,))
        await s.fire(ROOM_DUE, DUE)
        assert await s.room_lines(rid, "ben") == ["Room reminder: Angebot prüfen"]
        [notice] = await s.notices("anna")
        assert "no longer accessible" not in notice

    run(go())
