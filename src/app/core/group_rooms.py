"""Group rooms of the chat window (F-ASS-17, F-ASS-19, F-ASS-20, F-ASS-22; ADR 0054, 0057).

A room has a name, members and lines. Members are added by the creator or a
member with the room manager role; anyone may leave. Who is no member gets
the same answer as for a room that does not exist.

Lines written by people are shown to every member. An answer of the assistant
carries the audience stamp: the members it was computed for. A member outside
the stamp sees a fixed placeholder instead; only lines whose stamp covers
every current member go to the model (ASS-23-A6, ISB-T29).

Present are the members in the database at the moment an answer is released.
The member list is read when the question is asked and again under the room
lock right before the answer is kept; if it changed, the answer is thrown away
and the question computed again for the new members (ASS-23-A1).

When the gate left out hits of the asker's search that not every member may
see, the core sends the fixed note as a part of its own after the answer. It
is kept for the asker alone, beside the answer line and never in it, so every
other member's room is the same with and without it (ASS-24). Catching up
("What did I miss?") sends the model only lines the person may see, after her
read mark and her joining; every statement must name lines of exactly that
request as evidence, and nothing of the summary is stored (ASS-25).
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

from app.core.turn import SEND_PARTS, WITHHELD_NOTE, WITHHELD_PART, send_key

NAME_MAX = 80
TEXT_MAX = 4000
MEMBERS_MAX = 25  # ASS-22-A11, d&a F-R03
# A question is computed at most this often before it is dropped.
MAX_ROUNDS = 3
# Room lines are kept 90 days by default (ASS F-1); the installation may shorten
# or lengthen it within the bounds. The deletion run goes with the use of rooms,
# at most once per interval: no scheduler besides the due service (ADR 0041).
KEEP_DAYS = 90
KEEP_BOUNDS = (1, 365)
PURGE_EVERY_S = 600
# A question without an answer is forgotten after the time limit of a turn.
ASK_TTL_S = 15 * 60
ROOM_ID = re.compile(r"^[0-9a-f]{32}$")
PERSON = re.compile(r"^[A-Za-z0-9._@:-]{1,128}$")
ROOM_PREFIX = "room:"
INSTANCE = "web"

# Fixed texts (F-ASS-17, F-ASS-19; wording of ASS-23-A6). The page translates them.
ABOUT = "Assistant only uses in this room what all members may see."
HUMAN_LINES = "What members write here themselves, all members see."
PLACEHOLDER = (
    "This answer was written before you joined, for the members at that time, and is not "
    "shown to you. Ask the question again to get an answer for the current members."
)

# The note under an answer for its asker (F-ASS-20, wording of the specification).
NOTICE_LABEL = "Only visible to you"
# Ids of memory entries in an answer's stamp (ASS-07-A4).
USED_ROOM, USED_PERSONAL = "room:", "personal:"
USED_ID = re.compile(r"room:[0-9a-f]{32}|personal:[1-9][0-9]{0,18}")
NOTICE = WITHHELD_NOTE
NOTICE_BUTTON = "Show the full answer only to me"
PRIVATE_QUESTION = "Question from the room {room}: {question}"
# Catching up (F-ASS-22): at most this many lines, statements and references.
CATCH_UP_LINES = 200
STATEMENTS_MAX = 8
STATEMENT_CHARS = 300
REFS_MAX = 5
# Model requests of "What did I miss?" per person and room in a sliding window:
# a failing model leaves the read mark, so a member could ask on and on.
CATCH_UP_LIMIT = 5
CATCH_UP_WINDOW_S = 600
CATCH_UP_KEYS_MAX = 4096
CATCH_UP_DOWN = (
    "The summary is not possible right now because the model cannot be reached. Your"
    " reading position stays unchanged. You can read the messages from ‘Unread’"
    " in the room."
)
CATCH_UP_EMPTY = "Nothing new since you last read this room."
CATCH_UP_NONE = "No statement of the summary could be backed by a message of this room."
ASSISTANT = "Assistant"

Sender = Literal["person", "assistant"]


class RoomError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CatchUpError(RoomError):
    """No usable summary: the model is not there or answered outside the schema."""


class CatchUpLimit:
    """At most `CATCH_UP_LIMIT` catch-ups per person and room in `CATCH_UP_WINDOW_S`.

    Kept per process: it bounds the model requests one member can cause, not a
    quota. Expired entries are dropped when the table grows.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._seen: dict[tuple[str, str], list[float]] = {}

    def take(self, person: str, room_id: str) -> bool:
        now = self.clock()
        start = now - CATCH_UP_WINDOW_S
        if len(self._seen) > CATCH_UP_KEYS_MAX:
            self._seen = {k: v for k, v in self._seen.items() if v and v[-1] > start}
        times = [t for t in self._seen.get((person, room_id), []) if t > start]
        if len(times) >= CATCH_UP_LIMIT:
            self._seen[(person, room_id)] = times
            return False
        self._seen[(person, room_id)] = [*times, now]
        return True


def unknown() -> RoomError:
    """No such room, or not a member: the same answer for both (ASS-21-A3)."""
    return RoomError("ASSIST-ROOM-UNKNOWN")


def channel_room(room_id: str) -> str:
    return ROOM_PREFIX + room_id


def room_of_channel(room: str) -> str | None:
    """The room id of a channel room `room:<id>`; None for any other room."""
    rid = room.removeprefix(ROOM_PREFIX)
    return rid if room.startswith(ROOM_PREFIX) and ROOM_ID.fullmatch(rid) else None


@dataclass(frozen=True)
class Member:
    person: str
    name: str
    manager: bool
    joined_at: int


@dataclass(frozen=True)
class Room:
    id: str
    name: str
    created_by: str
    created_at: int
    members: tuple[Member, ...]

    @property
    def member_ids(self) -> frozenset[str]:
        return frozenset(m.person for m in self.members)

    def member(self, person: str) -> Member | None:
        return next((m for m in self.members if m.person == person), None)


@dataclass(frozen=True)
class Stamp:
    """The audience of an answer: the members it was computed for (F-ASS-19)."""

    members: frozenset[str]
    computed_at: int
    procedure: Mapping[str, str] = field(default_factory=dict)
    # The memory entries the round's model request carried (ASS-07-A4): ids only,
    # `room:<id>` of the room's entries and `personal:<id>` of the asker's own.
    memory_used: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "members": sorted(self.members),
            "computed_at": self.computed_at,
            "procedure_per_source": dict(sorted(self.procedure.items())),
        }
        if self.memory_used:
            out["memory_used"] = list(self.memory_used)
        return out

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Stamp:
        used = data.get("memory_used") or []
        return cls(
            frozenset(str(m) for m in data["members"]),
            int(data["computed_at"]),
            {str(k): str(v) for k, v in dict(data.get("procedure_per_source") or {}).items()},
            tuple(str(u) for u in used if isinstance(u, str) and USED_ID.fullmatch(u)),
        )


@dataclass(frozen=True)
class Line:
    seq: int
    room: str
    sender: Sender
    author: str  # the person who wrote it; the asker for an answer
    text: str
    at: int
    stamp: Stamp | None = None
    asked_by: str = ""


@dataclass(frozen=True)
class Shown:
    """A line as one member sees it; `notice` is the note under an answer, for its asker."""

    seq: int
    sender: Literal["person", "assistant", "notice"]
    author: str
    text: str
    at: int
    asked_by: str = ""
    placeholder: bool = False
    # The memory entries the answer's model request carried (ASS-07-A4): the
    # room's for every member inside the stamp, the asker's own only for her.
    used: tuple[str, ...] = ()


def shown(line: Line, viewer: str) -> Shown:
    """Human lines as written; an answer only inside its stamp, else the placeholder."""
    if line.sender == "assistant" and (line.stamp is None or viewer not in line.stamp.members):
        return Shown(line.seq, line.sender, "", PLACEHOLDER, line.at, line.asked_by, True)
    used = line.stamp.memory_used if line.stamp is not None else ()
    if viewer != line.asked_by:
        used = tuple(u for u in used if u.startswith(USED_ROOM))
    return Shown(line.seq, line.sender, line.author, line.text, line.at, line.asked_by, used=used)


def model_lines(lines: Iterable[Line], members: frozenset[str]) -> list[Line]:
    """What the model may see: human lines and answers whose stamp covers every member."""
    return [
        ln
        for ln in lines
        if ln.sender == "person" or (ln.stamp is not None and members <= ln.stamp.members)
    ]


def export_lines(lines: Iterable[Line], person: str) -> list[Line]:
    """A member's export: own lines and answers inside the own stamp (ASS-09-A4)."""
    return [
        ln
        for ln in lines
        if (ln.sender == "person" and ln.author == person)
        or (ln.sender == "assistant" and ln.stamp is not None and person in ln.stamp.members)
    ]


@dataclass(frozen=True)
class Ask:
    """A question to the assistant in a room, waiting for its answer."""

    id: str
    room: str
    asker: str
    line: int  # the person's line with the question
    members: frozenset[str]
    round: int
    at: int
    # An answer of this round is kept; later parts are kept only for these members.
    answered: bool = False

    @property
    def message_id(self) -> str:
        return f"{self.id}-{self.round}"

    def key(self, part: str) -> str:
        """The delivery key of one part of this round's answer in the room."""
        room = channel_room(self.room)
        return send_key(INSTANCE, room, self.message_id, room, part)

    def delivery_keys(self) -> list[str]:
        """The delivery keys the core gives the sends of this round in the room."""
        return [self.key(p) for p in SEND_PARTS]


@dataclass(frozen=True)
class Statement:
    text: str
    refs: tuple[int, ...]


@dataclass(frozen=True)
class CatchUp:
    statements: tuple[Statement, ...]
    lines: int  # how many lines went to the model; 0: nothing new


# The core's summary of lines: (lines as {id, author, text}) -> the model's answer.
Summarize = Callable[[list[dict[str, str]]], Awaitable[object]]


def kept_statements(raw: object, allowed: Iterable[str]) -> list[Statement]:
    """The statements whose every reference is a line of the request (ASS-25-A2).

    A statement without a reference, with more than five, or with one outside
    the lines that went to the model is dropped; at most eight are kept.
    """
    ids = frozenset(allowed)
    items = raw.get("aussagen") if isinstance(raw, Mapping) else None
    out: list[Statement] = []
    for item in items if isinstance(items, list) else []:
        text = item.get("text") if isinstance(item, Mapping) else None
        refs = item.get("belege") if isinstance(item, Mapping) else None
        if not isinstance(text, str) or not 0 < len(text.strip()) <= STATEMENT_CHARS:
            continue
        if not isinstance(refs, list) or not 0 < len(refs) <= REFS_MAX:
            continue
        if not all(isinstance(r, str) and r in ids for r in refs):
            continue
        out.append(Statement(text.strip(), tuple(int(r) for r in dict.fromkeys(refs))))
        if len(out) == STATEMENTS_MAX:
            break
    return out


@dataclass(frozen=True)
class Released:
    kind: Literal["sent", "again", "dropped", "stale", "notice"]
    line: Line | None = None
    ask: Ask | None = None
    question: str = ""


class Locked(Protocol):
    """The room under its lock: the members now and what may be written meanwhile."""

    room: Room

    @property
    def members(self) -> frozenset[str]: ...

    async def set_members(self, members: tuple[Member, ...]) -> None:
        """Replace the members; with none left the room goes with its lines."""
        ...

    async def asks(self) -> list[Ask]: ...

    async def answer(self, text: str, key: str, stamp: Stamp, asked_by: str) -> Line | None: ...

    async def again(self, ask: Ask, members: frozenset[str], at: int) -> Ask: ...

    async def answered(self, ask: Ask) -> None:
        """Note that an answer of the ask's round is kept."""
        ...

    async def drop(self, ask: Ask) -> None: ...

    async def question(self, ask: Ask) -> str: ...

    async def notice(self, ask: Ask, at: int) -> Line | None:
        """Keep the note under the answer of the ask's round for its asker; the answer line."""
        ...


class RoomStore(Protocol):
    async def create(self, room: Room) -> None: ...

    async def room(self, room_id: str, viewer: str) -> Room | None:
        """The room with its members, only for a member; None otherwise."""
        ...

    async def rooms_of(self, person: str) -> list[Room]: ...

    async def add_line(
        self, room_id: str, author: str, text: str, key: str, at: int
    ) -> Line | None: ...

    async def lines(self, room_id: str, viewer: str, *, after: int = 0) -> list[Line]: ...

    async def add_ask(self, ask: Ask) -> None: ...

    async def asker_of(self, room_id: str, key: str) -> str | None:
        """Who asked the question a delivery key belongs to; None for no such question."""
        ...

    def locked(self, room_id: str, actor: str) -> Any:
        """Async context manager: the room under its lock as `Locked`, or None."""
        ...

    async def purge(self, before: int) -> int: ...

    async def notices(self, room_id: str, viewer: str) -> dict[int, int]:
        """The viewer's own notes: answer line -> her question's line."""
        ...

    async def read(self, room_id: str, person: str) -> tuple[int, int] | None:
        """The person's read mark: (since, seen); None before her first visit."""
        ...

    async def set_read(self, room_id: str, person: str, since: int, seen: int) -> None: ...


class GroupRooms:
    """The rules of rooms over a store; every call names who acts."""

    def __init__(
        self,
        store: RoomStore,
        *,
        clock: Callable[[], float] = time.time,
        keep_days: int = KEEP_DAYS,
    ) -> None:
        if not KEEP_BOUNDS[0] <= keep_days <= KEEP_BOUNDS[1]:
            raise ValueError("room lines are kept 1 to 365 days")
        self.store, self.clock, self.keep_days = store, clock, keep_days
        self._purged_at = 0

    def _now(self) -> int:
        return int(self.clock())

    async def create(self, creator: str, creator_name: str, name: str) -> Room:
        name = name.strip()
        if not name or len(name) > NAME_MAX or not name.isprintable():
            raise RoomError("ASSIST-ROOM-NAME")
        now = self._now()
        room = Room(
            uuid.uuid4().hex,
            name,
            creator,
            now,
            (Member(creator, creator_name[:200], manager=True, joined_at=now),),
        )
        await self.store.create(room)
        return room

    async def visible(self, room_id: str, viewer: str) -> Room:
        if not ROOM_ID.fullmatch(room_id):
            raise unknown()
        room = await self.store.room(room_id, viewer)
        if room is None or viewer not in room.member_ids:
            raise unknown()
        return room

    async def rooms_of(self, person: str) -> list[Room]:
        return await self.store.rooms_of(person)

    async def add(self, room_id: str, actor: str, person: str, name: str) -> Room:
        if not PERSON.fullmatch(person):
            raise RoomError("ASSIST-ROOM-MEMBER")
        async with self._members(room_id, actor) as (room, set_members):
            me = room.member(actor)
            if me is None or not me.manager:
                raise RoomError("ASSIST-ROOM-MANAGER")
            if person in room.member_ids:
                raise RoomError("ASSIST-ROOM-MEMBER")
            if len(room.members) >= MEMBERS_MAX:
                raise RoomError("ASSIST-ROOM-FULL")
            new = Member(person, name[:200], manager=False, joined_at=self._now())
            await set_members((*room.members, new))
        return await self.visible(room_id, actor)

    async def remove(self, room_id: str, actor: str, person: str) -> None:
        """A manager removes a member; anyone removes themselves (leaving)."""
        async with self._members(room_id, actor) as (room, set_members):
            me = room.member(actor)
            if person != actor and (me is None or not me.manager):
                raise RoomError("ASSIST-ROOM-MANAGER")
            if person not in room.member_ids:
                raise unknown()
            await set_members(tuple(m for m in room.members if m.person != person))

    @asynccontextmanager
    async def _members(self, room_id: str, actor: str) -> AsyncIterator[tuple[Room, Any]]:
        """The room as of its lock, and the one way to change its members meanwhile."""
        await self.visible(room_id, actor)
        async with self.store.locked(room_id, actor) as locked:
            if locked is None:
                raise unknown()
            yield locked.room, locked.set_members

    async def say(self, room_id: str, author: str, text: str, key: str) -> Line:
        await self.visible(room_id, author)
        text = text.strip()
        if not text or len(text) > TEXT_MAX:
            raise RoomError("ASSIST-ROOM-TEXT")
        line = await self.store.add_line(room_id, author, text, key, self._now())
        if line is None:
            raise RoomError("ASSIST-ROOM-REPEAT")
        return line

    async def ask(self, room_id: str, asker: str, text: str, key: str) -> Ask:
        """Keep the question as the asker's line and note it with the members now."""
        line = await self.say(room_id, asker, text, key)
        room = await self.visible(room_id, asker)
        ask = Ask(uuid.uuid4().hex, room_id, asker, line.seq, room.member_ids, 0, self._now())
        await self.store.add_ask(ask)
        return ask

    async def view(self, room_id: str, viewer: str, *, after: int = 0) -> list[Shown]:
        await self.visible(room_id, viewer)
        await self.housekeep()
        notes = await self.store.notices(room_id, viewer)
        out = []
        for ln in await self.store.lines(room_id, viewer, after=after):
            seen = shown(ln, viewer)
            out.append(seen)
            if ln.seq in notes and not seen.placeholder and ln.asked_by == viewer:
                out.append(Shown(ln.seq, "notice", "", NOTICE, ln.at))
        return out

    async def private_question(self, room_id: str, viewer: str, seq: int) -> tuple[Room, Line]:
        """The viewer's question under whose answer she has a note; else no such room."""
        room = await self.visible(room_id, viewer)
        question = (await self.store.notices(room_id, viewer)).get(seq)
        found = (
            [] if question is None else await self.store.lines(room_id, viewer, after=question - 1)
        )
        line = next((ln for ln in found if ln.seq == question), None)
        if line is None or line.sender != "person" or line.author != viewer:
            raise unknown()
        return room, line

    async def _latest(self, room_id: str, viewer: str, after: int) -> int:
        lines = await self.store.lines(room_id, viewer, after=after)
        return lines[-1].seq if lines else after

    async def opened(self, room_id: str, viewer: str) -> int:
        """A visit of the room page: the mark before it stays for catching up; returns it."""
        await self.visible(room_id, viewer)
        mark = await self.store.read(room_id, viewer)
        since = mark[1] if mark else 0
        await self.store.set_read(
            room_id, viewer, since, await self._latest(room_id, viewer, since)
        )
        return since

    async def seen(self, room_id: str, viewer: str) -> None:
        """New lines drawn while the page is open count as read."""
        mark = await self.store.read(room_id, viewer)
        since, seen = mark or (0, 0)
        latest = await self._latest(room_id, viewer, seen)
        if latest > seen:
            await self.store.set_read(room_id, viewer, since, latest)

    async def since(self, room_id: str, viewer: str) -> int:
        mark = await self.store.read(room_id, viewer)
        return mark[0] if mark else 0

    async def catch_up(self, room_id: str, viewer: str, summarize: Summarize) -> CatchUp:
        """ "What did I miss?" (F-ASS-22): a summary with evidence, for the viewer only.

        The model gets the lines after the read mark and after the viewer joined,
        human lines and answers inside her stamp, at most the latest 200 (ASS-25-A3,
        A4). Without a usable answer the read mark stays.
        """
        room = await self.visible(room_id, viewer)
        me = room.member(viewer)
        mark = await self.store.read(room_id, viewer)
        since = mark[0] if mark else 0
        names = {m.person: m.name or m.person for m in room.members}
        eligible = [
            ln
            for ln in await self.store.lines(room_id, viewer, after=since)
            if me is not None
            and ln.at >= me.joined_at
            and (ln.sender == "person" or (ln.stamp is not None and viewer in ln.stamp.members))
        ][-CATCH_UP_LINES:]
        if not eligible:
            return CatchUp((), 0)
        request = [
            {
                "id": str(ln.seq),
                "author": ASSISTANT if ln.sender == "assistant" else names.get(ln.author, ""),
                "text": ln.text,
            }
            for ln in eligible
        ]
        kept = kept_statements(await summarize(request), (r["id"] for r in request))
        last = eligible[-1].seq
        await self.store.set_read(room_id, viewer, last, max(last, mark[1] if mark else 0))
        return CatchUp(tuple(kept), len(request))

    async def context(self, room_id: str, asker: str) -> list[Line]:
        """The lines a model call of this room may see, for the members now (ASS-23-A3)."""
        room = await self.visible(room_id, asker)
        return model_lines(await self.store.lines(room_id, asker), room.member_ids)

    async def current(self, room_id: str, key: str) -> Ask | None:
        """The question a delivery key belongs to, while its round holds (ADR 0058).

        Only while the asker is a member and the members are those the round
        was computed for; a wish of the core is carried out only then.
        """
        asker = await self.store.asker_of(room_id, key)
        if asker is None:
            return None
        async with self.store.locked(room_id, asker) as locked:
            if locked is None:
                return None
            now = self._now()
            for ask in await locked.asks():
                if key in ask.delivery_keys() and now - ask.at <= ASK_TTL_S:
                    members = locked.members
                    return ask if ask.members == members and ask.asker in members else None
        return None

    async def release(
        self, room_id: str, key: str, text: str, *, used: tuple[str, ...] = ()
    ) -> Released:
        """Keep an answer under the room lock if the members are unchanged (ASS-23-A1).

        `used` names the memory entries of the round's model request; the stamp
        of the kept answer carries them (ASS-07-A4).
        """
        asker = await self.store.asker_of(room_id, key)
        if asker is None:
            return Released("stale")
        async with self.store.locked(room_id, asker) as locked:
            if locked is None:
                # The asker left: nothing is kept in the room for her question.
                return Released("dropped")
            now = self._now()
            found = None
            for ask in await locked.asks():
                if now - ask.at > ASK_TTL_S:
                    await locked.drop(ask)
                elif key in ask.delivery_keys():
                    found = ask
            if found is None:
                return Released("stale")
            current = locked.members
            if key == found.key(WITHHELD_PART):
                # The note stands only under an answer kept for these very members;
                # it never starts a round and never ends one (ASS-24).
                if not found.answered or current != found.members:
                    return Released("stale")
                line = await locked.notice(found, now)
                return Released("notice", line=line, ask=found) if line else Released("stale")
            if current == found.members:
                stamp = Stamp(current, now, memory_used=used)
                line = await locked.answer(text, key, stamp, asked_by=found.asker)
                if not found.answered:
                    await locked.answered(found)
                return Released("sent", line=line, ask=found)
            if found.answered:
                # The round was answered for the members then: a repeat or a later
                # part of it is neither kept nor asked again for the members now.
                await locked.drop(found)
                return Released("stale")
            if found.asker not in current or found.round + 1 >= MAX_ROUNDS:
                await locked.drop(found)
                return Released("dropped", ask=found)
            again = await locked.again(found, current, now)
            return Released("again", ask=again, question=await locked.question(again))

    async def purge(self, *, days: int | None = None) -> int:
        """The deletion run: room lines older than the period go (ASS-21-A5)."""
        self._purged_at = self._now()
        return await self.store.purge(self._now() - (days or self.keep_days) * 86400)

    async def housekeep(self) -> None:
        """The deletion run when rooms are used, at most once per interval."""
        if self._now() - self._purged_at >= PURGE_EVERY_S:
            await self.purge()


# -- in memory (tests and the stand-in) --------------------------------------------


@dataclass
class _MemoryRoom:
    room: Room
    lines: list[Line] = field(default_factory=list)
    asks: dict[str, Ask] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # (answer line, person) -> question line; person -> (since, seen)
    notes: dict[tuple[int, str], int] = field(default_factory=dict)
    reads: dict[str, tuple[int, int]] = field(default_factory=dict)


class _MemoryLocked:
    def __init__(self, store: MemoryRoomStore, r: _MemoryRoom) -> None:
        self.store, self.r = store, r

    @property
    def room(self) -> Room:
        return self.r.room

    @property
    def members(self) -> frozenset[str]:
        return self.r.room.member_ids

    async def set_members(self, members: tuple[Member, ...]) -> None:
        self.r.room = replace(self.r.room, members=members)
        # A member's own rows go with her membership, as in the database.
        kept = {m.person for m in members}
        self.r.notes = {k: v for k, v in self.r.notes.items() if k[1] in kept}
        self.r.reads = {p: v for p, v in self.r.reads.items() if p in kept}
        if not members:
            self.store._rooms.pop(self.r.room.id, None)  # noqa: SLF001 - its own store

    async def asks(self) -> list[Ask]:
        return list(self.r.asks.values())

    async def answer(self, text: str, key: str, stamp: Stamp, asked_by: str) -> Line | None:
        return self.store.append(
            self.r, "assistant", asked_by, text, key=key, at=stamp.computed_at, stamp=stamp
        )

    async def again(self, ask: Ask, members: frozenset[str], at: int) -> Ask:
        new = replace(ask, members=members, round=ask.round + 1, at=at, answered=False)
        self.r.asks[ask.id] = new
        return new

    async def answered(self, ask: Ask) -> None:
        if ask.id in self.r.asks:
            self.r.asks[ask.id] = replace(self.r.asks[ask.id], answered=True)

    async def drop(self, ask: Ask) -> None:
        self.r.asks.pop(ask.id, None)

    async def question(self, ask: Ask) -> str:
        return next((ln.text for ln in self.r.lines if ln.seq == ask.line), "")

    async def notice(self, ask: Ask, at: int) -> Line | None:
        del at
        key = ask.key("answer")
        line = next((ln for ln in self.r.lines if self.store.keys_of.get(ln.seq) == key), None)
        if line is not None:
            self.r.notes[(line.seq, ask.asker)] = ask.line
        return line


@dataclass
class MemoryRoomStore:
    _rooms: dict[str, _MemoryRoom] = field(default_factory=dict)
    _keys: set[str] = field(default_factory=set)
    _seq: int = 0
    keys_of: dict[int, str] = field(default_factory=dict)

    def append(  # noqa: PLR0913 - the parts of one line
        self,
        r: _MemoryRoom,
        sender: Sender,
        author: str,
        text: str,
        *,
        key: str,
        at: int,
        stamp: Stamp | None = None,
    ) -> Line | None:
        if key in self._keys:
            return None  # a repeat of a delivered line (NF-09)
        self._keys.add(key)
        self._seq += 1
        self.keys_of[self._seq] = key
        line = Line(self._seq, r.room.id, sender, author, text, at, stamp, author if stamp else "")
        r.lines.append(line)
        return line

    async def create(self, room: Room) -> None:
        self._rooms[room.id] = _MemoryRoom(room)

    def _of(self, room_id: str, viewer: str) -> _MemoryRoom | None:
        r = self._rooms.get(room_id)
        if r is None or (viewer and viewer not in r.room.member_ids):
            return None
        return r

    async def room(self, room_id: str, viewer: str) -> Room | None:
        r = self._of(room_id, viewer)
        return None if r is None else r.room

    async def rooms_of(self, person: str) -> list[Room]:
        return sorted(
            (r.room for r in self._rooms.values() if person in r.room.member_ids),
            key=lambda room: (room.created_at, room.id),
        )

    async def add_line(
        self, room_id: str, author: str, text: str, key: str, at: int
    ) -> Line | None:
        r = self._of(room_id, author)
        return None if r is None else self.append(r, "person", author, text, key=key, at=at)

    async def lines(self, room_id: str, viewer: str, *, after: int = 0) -> list[Line]:
        r = self._of(room_id, viewer)
        return [] if r is None else [ln for ln in r.lines if ln.seq > after]

    async def add_ask(self, ask: Ask) -> None:
        r = self._of(ask.room, ask.asker)
        if r is not None:
            r.asks[ask.id] = ask

    async def asker_of(self, room_id: str, key: str) -> str | None:
        r = self._rooms.get(room_id)
        found = (a for a in (r.asks.values() if r else ()) if key in a.delivery_keys())
        return next((a.asker for a in found), None)

    @asynccontextmanager
    async def locked(self, room_id: str, actor: str) -> AsyncIterator[_MemoryLocked | None]:
        r = self._of(room_id, actor)
        if r is None:
            yield None
            return
        async with r.lock:
            yield _MemoryLocked(self, r)

    async def purge(self, before: int) -> int:
        n = 0
        for r in self._rooms.values():
            keep = [ln for ln in r.lines if ln.at >= before]
            n += len(r.lines) - len(keep)
            r.lines = keep
            left = {ln.seq for ln in keep}
            r.notes = {k: v for k, v in r.notes.items() if k[0] in left}
        return n

    async def notices(self, room_id: str, viewer: str) -> dict[int, int]:
        r = self._of(room_id, viewer)
        if r is None:
            return {}
        return {line: q for (line, person), q in r.notes.items() if person == viewer}

    async def read(self, room_id: str, person: str) -> tuple[int, int] | None:
        r = self._of(room_id, person)
        return None if r is None else r.reads.get(person)

    async def set_read(self, room_id: str, person: str, since: int, seen: int) -> None:
        r = self._of(room_id, person)
        if r is not None:
            r.reads[person] = (since, seen)
