"""Room reminders (F-ASS-16, ASS-27; d&a 2.7 and 2.9; ADR 0058).

A room reminder belongs to the room: every member sees it and may cancel it,
and the room shows who cancelled it. It carries the text of the person who set
it and sources by reference only, never their content.

At its due time it gives exactly one line in the room, for the members of that
moment, and each of them one notice of their own by their own preference and
quiet hours. Membership is checked at every delivery: whoever left the room
gets nothing, also not a notice that waited for the end of her quiet hours. A
source is linked in the room only when every member may open it; otherwise the
line leaves it out and says that something was left out (ASS-24). A notice
links a source only when its member may open it.

The due service sees the jobs `room_due` and `room_notice` like any other job:
id, kind and due time, no text, no room, no person (ADR 0041).
"""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from app.channels.web import WebChat
from app.core.delivery import (
    CHAT,
    MAIL,
    NONE,
    Delivery,
    MailError,
    Ref,
    compose_mail,
    late_line,
    quiet_end,
)
from app.core.group_rooms import GroupRooms, RoomError, Stamp
from app.core.memory import is_resource
from app.core.reminders import EARLY_S, LATE_S, Job, Outcome, Stopped, clean_text, stamp
from app.i18n.catalog import translate

ROOM_DUE = "room_due"
ROOM_NOTICE = "room_notice"
KINDS = (ROOM_DUE, ROOM_NOTICE)
# Planned reminders of one room at most.
OPEN_MAX = 50
REFS_MAX = 3
# A room reminder is planned at least this far ahead, at most a year.
AHEAD = timedelta(seconds=60)
HORIZON = timedelta(days=366)
STATES = ("geplant", "zugestellt", "abgesagt")
# Fixed texts; English is the source, German in the catalogue.
LINE = "Room reminder: {text}"
NOTICE = "Room reminder in {room}: {text}"
LINKED = "Linked source: {link}"
LEFT_OUT = "Some content is left out here because not every member of this room may see it."
UNREACHABLE = "A linked source is no longer accessible to you."
CANCELLED = "{name} cancelled the room reminder: {text}"


@dataclass(frozen=True)
class RoomReminder:
    id: str
    room: str
    text: str
    due_at: datetime
    tz: str
    created_by: str
    state: str = "geplant"
    refs: tuple[Ref, ...] = ()
    changed_by: str = ""
    changed_at: datetime | None = None


@dataclass(frozen=True)
class RoomDue:
    """What a due job of a room stands for, read at delivery."""

    reminder: RoomReminder
    room_name: str
    members: frozenset[str]
    kind: str
    # The member a waiting notice is for; "" for the reminder itself.
    person: str = ""
    job_id: str = ""


class RoomReminderStore(Protocol):
    async def create(self, actor: str, r: RoomReminder, *, limit: int) -> bool:
        """Keep the reminder and its due job; False when the room holds `limit` planned.

        A reminder with an id kept already stays as it is, with its one job: True.
        """
        ...

    async def listing(self, room_id: str, viewer: str) -> list[RoomReminder]: ...

    async def cancel(self, room_id: str, actor: str, rid: str, at: datetime) -> RoomReminder | None:
        """Cancel a planned reminder and drop its open jobs; None when there is none."""
        ...

    async def due(self, job_id: str) -> RoomDue | None:
        """The job's reminder with the room's members now; None for an unknown or used job."""
        ...

    async def delivered(self, due: RoomDue, at: datetime) -> None: ...

    async def notice_later(self, due: RoomDue, person: str, at: datetime) -> None:
        """A job that gives the member her notice at `at` (end of her quiet hours)."""
        ...

    async def claim(self, key: str) -> bool:
        """True once per key: a notice by mail goes out at most once."""
        ...

    async def unclaim(self, key: str) -> None:
        """The relay refused the mail: the key is free for a later attempt."""
        ...


def hex_id(rid: str) -> str | None:
    """A reminder id as 32 hex characters, from that form or the canonical one; else None."""
    try:
        return uuid.UUID(rid).hex if len(rid) in (32, 36) else None
    except ValueError:
        return None


def _hex(r: RoomReminder) -> RoomReminder:
    """One form of the id on every way out: the one pages, anchors and routes use."""
    key = hex_id(r.id)
    return r if key is None or key == r.id else replace(r, id=key)


class RoomReminders:
    """Planning, listing and cancelling in a room; every call names who acts."""

    def __init__(
        self,
        rooms: GroupRooms,
        store: RoomReminderStore,
        *,
        clock: Callable[[], float] = time.time,
        lang: str = "de",
    ) -> None:
        self.rooms, self.store, self.clock, self.lang = rooms, store, clock, lang

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.clock(), UTC)

    async def plan(  # noqa: PLR0913 - a reminder with its parts
        self,
        room_id: str,
        actor: str,
        text: str,
        due_at: datetime,
        *,
        tz: str,
        refs: tuple[Ref, ...] = (),
        rid: str = "",
    ) -> RoomReminder:
        """Plan a reminder; `rid` (32 hex) keeps a repeat of one wish as one reminder."""
        await self.rooms.visible(room_id, actor)
        if rid and hex_id(rid) != rid:
            raise RoomError("ASSIST-ROOM-REMINDER-UNKNOWN")
        cleaned = clean_text(text)
        if cleaned is None or len(refs) > REFS_MAX:
            raise RoomError("ASSIST-ROOM-REMINDER-TEXT")
        now = self._now()
        if due_at.tzinfo is None or not now + AHEAD <= due_at <= now + HORIZON:
            raise RoomError("ASSIST-ROOM-REMINDER-TIME")
        r = RoomReminder(
            rid or uuid.uuid4().hex, room_id, cleaned, due_at.astimezone(UTC), tz, actor
        )
        r = replace(r, refs=refs)
        if not await self.store.create(actor, r, limit=OPEN_MAX):
            raise RoomError("ASSIST-ROOM-REMINDER-FULL")
        return r

    async def listing(self, room_id: str, viewer: str) -> list[RoomReminder]:
        await self.rooms.visible(room_id, viewer)
        return [_hex(r) for r in await self.store.listing(room_id, viewer)]

    async def cancel(self, room_id: str, actor: str, rid: str) -> RoomReminder:
        """Any member cancels; the room says who did (ASS-27-A3)."""
        room = await self.rooms.visible(room_id, actor)
        key = hex_id(rid)
        if key is None:
            raise RoomError("ASSIST-ROOM-REMINDER-UNKNOWN")
        now = self._now()
        found = await self.store.cancel(room_id, actor, key, now)
        if found is None:
            raise RoomError("ASSIST-ROOM-REMINDER-UNKNOWN")
        done = _hex(found)
        me = room.member(actor)
        name = (me.name if me else "") or actor
        text = translate(CANCELLED, self.lang).format(name=name, text=done.text)
        await post(self.rooms, room_id, actor, text, key=f"room-reminder-cancel:{done.id}", at=now)
        return done


async def post(
    rooms: GroupRooms, room_id: str, actor: str, text: str, *, key: str, at: datetime
) -> bool:
    """One line of the assistant in the room, for the members under the room lock now.

    Once by its key; `actor` is a member in whose transaction the line is written.
    """
    async with rooms.store.locked(room_id, actor) as locked:
        if locked is None:
            return False
        stamp_now = Stamp(locked.members, int(at.timestamp()))
        return await locked.answer(text, key, stamp_now, asked_by="") is not None


Delivered = Callable[[str, str], None]


async def _sees_all(delivery: Delivery, members: frozenset[str], ref: Ref) -> str | None:
    """The source's address when every member may open it now, else None."""
    if delivery.refs is None or not members:
        return None
    link = None
    for m in sorted(members):
        try:
            link = await delivery.refs.link(m, ref)
        except Exception:  # noqa: BLE001 - a check that fails never opens a source
            return None
        if link is None:
            return None
    return link


async def _own(delivery: Delivery, person: str, ref: Ref) -> str | None:
    if delivery.refs is None:
        return None
    try:
        return await delivery.refs.link(person, ref)
    except Exception:  # noqa: BLE001 - a check that fails never opens a source
        return None


async def room_text(due: RoomDue, delivery: Delivery, *, lang: str, now: datetime) -> str:
    """The room's line: the creator's text, sources every member may open, else a notice."""
    r = due.reminder
    lines = [translate(LINE, lang).format(text=r.text)]
    links = [await _sees_all(delivery, due.members, ref) for ref in r.refs if is_resource(ref)]
    lines += [translate(LINKED, lang).format(link=link) for link in links if link]
    if any(link is None for link in links):
        lines.append(translate(LEFT_OUT, lang))
    if (now - r.due_at).total_seconds() > LATE_S:
        lines.append(late_line(r.due_at, ZoneInfo(r.tz), lang))
    return "\n".join(lines)


async def notice_text(
    due: RoomDue, person: str, delivery: Delivery, *, lang: str, now: datetime
) -> str:
    r = due.reminder
    lines = [translate(NOTICE, lang).format(room=due.room_name, text=r.text)]
    links = [await _own(delivery, person, ref) for ref in r.refs if is_resource(ref)]
    lines += [translate(LINKED, lang).format(link=link) for link in links if link]
    if any(link is None for link in links):
        lines.append(translate(UNREACHABLE, lang))
    if (now - r.due_at).total_seconds() > LATE_S:
        lines.append(late_line(r.due_at, ZoneInfo(r.tz), lang))
    return "\n".join(lines)


@dataclass
class _Run:
    store: RoomReminderStore
    chat: WebChat
    delivery: Delivery
    lang: str
    now: datetime
    delivered_to: Delivered | None = None
    deferred_for: Callable[[str], None] | None = None
    undelivered: Callable[[str], None] | None = None
    sent: list[str] = field(default_factory=list)

    async def notice(self, due: RoomDue, person: str) -> None:
        """One notice for one member, by her preference; at the end of her quiet hours."""
        prefs = await self.delivery.prefs_of(person)
        zone = ZoneInfo(prefs.time_zone or due.reminder.tz)
        until = quiet_end(self.now, prefs, zone)
        if until is not None:
            await self.store.notice_later(due, person, until)
            if self.deferred_for is not None:
                self.deferred_for(person)
            return
        key = f"room-notice:{due.reminder.id}:{person}"
        text = await notice_text(due, person, self.delivery, lang=self.lang, now=self.now)
        fallback = [] if prefs.fallback == NONE else [prefs.fallback]
        for channel in [prefs.preferred, *fallback]:
            if channel == CHAT:
                # A line with this key exists already: given before, nothing new.
                if await self.chat.add(person, "assistant", text, key) is not None:
                    self._done(person, "chat")
                return
            if channel == MAIL and await self._mail(due, person, key):
                return
        # No channel took it: said in the audit, never silently lost (ASS-27-A1).
        if self.undelivered is not None:
            self.undelivered(person)

    async def _mail(self, due: RoomDue, person: str, key: str) -> bool:
        d = self.delivery
        if not d.mail_ready:
            return False
        assert d.addresses is not None and d.mailer is not None and d.mail is not None  # noqa: S101
        to = await d.addresses.address(person)
        if not to:
            return False
        r = due.reminder
        zone = ZoneInfo(r.tz)
        late = (
            late_line(r.due_at, zone, self.lang)
            if (self.now - r.due_at).total_seconds() > LATE_S
            else ""
        )
        # The text and a link only: no source, not even its title (KE-25).
        text = translate(NOTICE, self.lang).format(room=due.room_name, text=r.text)
        mail = compose_mail(
            d.mail,
            to,
            text=text,
            due_at=r.due_at,
            zone=zone,
            late=late,
            lang=self.lang,
            now=self.now,
        )
        # Kept as a digest: the claim names neither the reminder nor the person.
        # Claimed before the send, so a crash after it never sends twice; freed
        # again when the relay refuses, so a later attempt may still send.
        claim = hashlib.sha256((key + ":mail").encode()).hexdigest()
        if not await self.store.claim(claim):
            return True  # sent before
        try:
            await d.mailer.send(mail)
        except MailError:
            await self.store.unclaim(claim)
            return False
        self._done(person, "mail")
        return True

    def _done(self, person: str, channel: str) -> None:
        self.sent.append(person)
        if self.delivered_to is not None:
            self.delivered_to(person, channel)


async def deliver_room(  # noqa: PLR0913 - one job with what it reports
    rooms: GroupRooms,
    store: RoomReminderStore,
    chat: WebChat,
    job: Job,
    *,
    now: datetime,
    stopped: Stopped,
    delivery: Delivery | None = None,
    lang: str = "de",
    delivered_to: Delivered | None = None,
    deferred_for: Callable[[str], None] | None = None,
    posted: Callable[[RoomDue], None] | None = None,
    undelivered: Callable[[str], None] | None = None,
) -> Outcome:
    """Deliver a due room reminder, or a member's notice that waited for her quiet hours.

    `settled`: unknown job, cancelled reminder, nobody left, or the member of a
    waiting notice left the room. `early`: not yet due. `stopped`: a stop
    holds the person who set the reminder; the job stays.
    """
    if job.kind not in KINDS:
        return "settled"
    due = await store.due(job.job_id)
    if due is None or due.reminder.state == "abgesagt" or not due.members:
        return "settled"
    r = due.reminder
    if (job.due_at - now).total_seconds() > EARLY_S:
        return "early"
    if await stopped(due.person or r.created_by):
        return "stopped"
    run = _Run(
        store, chat, delivery or Delivery(), lang, now, delivered_to, deferred_for, undelivered
    )
    if job.kind == ROOM_NOTICE:
        # Membership at delivery: a former member gets nothing (ASS-27).
        if due.person in due.members:
            await run.notice(due, due.person)
        return "delivered" if run.sent else "settled"
    text = await room_text(due, run.delivery, lang=lang, now=now)
    key = f"room-reminder:{r.id}:{stamp(r.due_at)}"
    # Written as a member present now; the line is for everyone present.
    if await post(rooms, r.room, min(due.members), text, key=key, at=now) and posted is not None:
        posted(due)
    for person in sorted(due.members):
        await run.notice(due, person)
    await store.delivered(due, now)
    return "delivered"


# -- in memory (tests and the stand-in) --------------------------------------------


@dataclass
class _MemJob:
    reminder: str
    kind: str
    due_at: datetime
    person: str = ""
    fired: bool = False


@dataclass
class MemoryRoomReminders:
    """Room reminders beside an in-memory room store; the rules check membership first."""

    rooms: GroupRooms
    reminders: dict[str, RoomReminder] = field(default_factory=dict)
    jobs: dict[str, _MemJob] = field(default_factory=dict)
    claimed: set[str] = field(default_factory=set)

    async def create(self, actor: str, r: RoomReminder, *, limit: int) -> bool:
        del actor
        if r.id in self.reminders:
            return True  # the same wish again: kept once
        planned = [x for x in self.reminders.values() if x.room == r.room and x.state == "geplant"]
        if len(planned) >= limit:
            return False
        self.reminders[r.id] = r
        self.jobs[uuid.uuid4().hex] = _MemJob(r.id, ROOM_DUE, r.due_at)
        return True

    async def listing(self, room_id: str, viewer: str) -> list[RoomReminder]:
        del viewer
        found = [r for r in self.reminders.values() if r.room == room_id]
        return sorted(found, key=lambda r: (r.due_at, r.id))

    async def cancel(self, room_id: str, actor: str, rid: str, at: datetime) -> RoomReminder | None:
        r = self.reminders.get(rid)
        if r is None or r.room != room_id or r.state != "geplant":
            return None
        self.reminders[rid] = replace(r, state="abgesagt", changed_by=actor, changed_at=at)
        for jid, j in list(self.jobs.items()):
            if j.reminder == rid and not j.fired:
                del self.jobs[jid]
        return self.reminders[rid]

    async def due(self, job_id: str) -> RoomDue | None:
        j = self.jobs.get(job_id)
        if j is None or j.fired:
            return None
        r = self.reminders.get(j.reminder)
        room = await self.rooms.store.room(r.room, "") if r else None
        if r is None or room is None:
            return None
        return RoomDue(r, room.name, room.member_ids, j.kind, j.person, job_id)

    async def delivered(self, due: RoomDue, at: datetime) -> None:
        r = self.reminders[due.reminder.id]
        self.reminders[r.id] = replace(r, state="zugestellt", changed_at=at)
        for j in self.jobs.values():
            if j.reminder == r.id and j.kind == ROOM_DUE:
                j.fired = True

    async def notice_later(self, due: RoomDue, person: str, at: datetime) -> None:
        self.jobs[uuid.uuid4().hex] = _MemJob(due.reminder.id, ROOM_NOTICE, at, person)

    async def claim(self, key: str) -> bool:
        if key in self.claimed:
            return False
        self.claimed.add(key)
        return True

    async def unclaim(self, key: str) -> None:
        self.claimed.discard(key)
