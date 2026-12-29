"""Room memory (F-ASS-21, ASS-26; d&a 2.3 and 2.4; ADR 0058).

An entry of a room belongs to the room, not to the person who wrote it: its
label is `raum:<id>` and it keeps its evidence (the line it came from, the
time and who created it). Every member sees, changes and deletes it; each
change names who made it. Leaving the room changes nothing about the entry,
only who sees it.

Membership is checked on every use, with the member list of that moment:
whoever left gets the same answer as for a room that does not exist, and an
entry of a room only ever goes into a model request of that room, never into
a direct conversation (the core takes it from the room's question only).

An entry that references a source is shown locked, without its text, to a
member who may not open every source, and it is not used in the room while
such a member is present (ASS-26-A3): what goes into the room's model request
must be visible to everyone present (d&a 2.4). A check that fails counts as
not visible.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Protocol

from app.core.delivery import Ref, RefCheck
from app.core.group_rooms import GroupRooms, RoomError
from app.core.memory import is_resource

TEXT_MAX = 2000
# Entries of one room at most; and how many go into one model request (ASS-07-A5).
ENTRIES_MAX = 200
PER_STEP = 20
REFS_MAX = 3
LABEL_PREFIX = "raum:"
ID = re.compile(r"[0-9a-f]{32}")
# The rights label of an entry as the module API names it (ISB-B06, ASS-26-A4).
ROOM_RIGHTS, SOURCE_RIGHTS = "raum", "quelle"
# Fixed texts (F-ASS-08 label table; the page translates them).
LABEL = "For everyone in the room {name}"
LOCKED = (
    "You may not see the source of this entry. It is not used in this room while you are a member."
)


@dataclass(frozen=True)
class RoomEntry:
    id: str
    room: str
    text: str
    created_by: str
    created_at: int
    # The room line the entry came from; 0 when it was written by hand.
    origin_seq: int = 0
    refs: tuple[Ref, ...] = ()
    changed_by: str = ""
    changed_at: int = 0
    version: int = 1

    @property
    def label(self) -> str:
        return LABEL_PREFIX + self.room


@dataclass(frozen=True)
class ShownEntry:
    """An entry as one member sees it: a locked entry has no text."""

    id: str
    label: str
    text: str
    locked: bool
    created_by: str
    created_at: int
    origin_seq: int
    changed_by: str
    changed_at: int
    version: int
    # `quelle` when the entry names sources, else `raum` (ISB-B06); the sources
    # (ids only, never a title) only for a member who may open every one.
    rights: str = ROOM_RIGHTS
    sources: tuple[Ref, ...] = ()


class RoomMemoryStore(Protocol):
    async def add(self, actor: str, entry: RoomEntry, *, limit: int) -> bool:
        """Keep the entry; False when the room holds `limit` entries already.

        An entry with an id the room holds already is kept once: True, unchanged.
        """
        ...

    async def entries(self, room_id: str, viewer: str) -> list[RoomEntry]:
        """The room's entries, newest first, for a member; [] otherwise."""
        ...

    async def change(
        self, room_id: str, actor: str, entry_id: str, *, text: str, version: int, at: int
    ) -> RoomEntry | None:
        """The entry with the new text, or None for no such entry or another version."""
        ...

    async def delete(self, room_id: str, actor: str, entry_id: str) -> bool: ...


def clean(text: str) -> str:
    text = text.strip()
    if not text or len(text) > TEXT_MAX or not all(ch.isprintable() or ch == "\n" for ch in text):
        raise RoomError("ASSIST-ROOM-MEMORY-TEXT")
    return text


class RoomMemory:
    """The rules of room memory over a store; every call names who acts."""

    def __init__(
        self,
        rooms: GroupRooms,
        store: RoomMemoryStore,
        *,
        refs: RefCheck | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.rooms, self.store, self.refs, self.clock = rooms, store, refs, clock

    async def sees(self, person: str, refs: Iterable[Ref]) -> bool:
        """Whether the person may open every source now; unchecked counts as no."""
        for ref in refs:
            if self.refs is None or not is_resource(ref):
                return False
            try:
                link = await self.refs.link(person, ref)
            except Exception:  # noqa: BLE001 - a check that fails never opens a source
                return False
            if link is None:
                return False
        return True

    async def remember(
        self,
        room_id: str,
        actor: str,
        text: str,
        *,
        origin_seq: int = 0,
        refs: tuple[Ref, ...] = (),
        entry_id: str = "",
    ) -> RoomEntry:
        """Keep an entry; `entry_id` (32 hex) keeps a repeat of one wish as one entry."""
        await self.rooms.visible(room_id, actor)
        if entry_id and not ID.fullmatch(entry_id):
            raise RoomError("ASSIST-ROOM-MEMORY-UNKNOWN")
        text = clean(text)
        if len(refs) > REFS_MAX:
            raise RoomError("ASSIST-ROOM-MEMORY-TEXT")
        if origin_seq:
            # The evidence names a line of this room, never one of another.
            lines = await self.rooms.store.lines(room_id, actor, after=origin_seq - 1)
            if not lines or lines[0].seq != origin_seq:
                raise RoomError("ASSIST-ROOM-MEMORY-ORIGIN")
        entry = RoomEntry(
            entry_id or uuid.uuid4().hex, room_id, text, actor, int(self.clock()), origin_seq, refs
        )
        if not await self.store.add(actor, entry, limit=ENTRIES_MAX):
            raise RoomError("ASSIST-ROOM-MEMORY-FULL")
        return entry

    async def view(self, room_id: str, viewer: str) -> list[ShownEntry]:
        await self.rooms.visible(room_id, viewer)
        out = []
        for e in await self.store.entries(room_id, viewer):
            locked = not await self.sees(viewer, e.refs)
            out.append(
                ShownEntry(
                    e.id,
                    e.label,
                    "" if locked else e.text,
                    locked,
                    e.created_by,
                    e.created_at,
                    e.origin_seq,
                    e.changed_by,
                    e.changed_at,
                    e.version,
                    SOURCE_RIGHTS if e.refs else ROOM_RIGHTS,
                    () if locked else e.refs,
                )
            )
        return out

    async def _own_view(self, room_id: str, actor: str, entry_id: str) -> RoomEntry:
        await self.rooms.visible(room_id, actor)
        found = next(
            (e for e in await self.store.entries(room_id, actor) if e.id == entry_id), None
        )
        if found is None:
            raise RoomError("ASSIST-ROOM-MEMORY-UNKNOWN")
        return found

    async def change(
        self, room_id: str, actor: str, entry_id: str, text: str, version: int
    ) -> RoomEntry:
        text = clean(text)
        found = await self._own_view(room_id, actor, entry_id)
        if not await self.sees(actor, found.refs):
            # What the member cannot see, she cannot rewrite either; deleting stays.
            raise RoomError("ASSIST-ROOM-MEMORY-LOCKED")
        changed = await self.store.change(
            room_id, actor, entry_id, text=text, version=version, at=int(self.clock())
        )
        if changed is None:
            raise RoomError("ASSIST-ROOM-MEMORY-CHANGED")
        return changed

    async def forget(self, room_id: str, actor: str, entry_id: str) -> None:
        await self._own_view(room_id, actor, entry_id)
        if not await self.store.delete(room_id, actor, entry_id):
            raise RoomError("ASSIST-ROOM-MEMORY-UNKNOWN")

    async def for_model(self, room_id: str, asker: str, members: frozenset[str]) -> tuple[str, ...]:
        """The texts a model request of the room may carry, for the members given."""
        return tuple(e.text for e in await self.model_entries(room_id, asker, members))

    async def model_entries(
        self, room_id: str, asker: str, members: frozenset[str]
    ) -> list[RoomEntry]:
        """The entries a model request of the room may carry, for the members given.

        The asker must still be a member. An entry with a source goes only when
        every member may open every source now.
        """
        await self.rooms.visible(room_id, asker)
        out: list[RoomEntry] = []
        for e in await self.store.entries(room_id, asker):
            if len(out) >= PER_STEP:
                break
            if all([await self.sees(m, e.refs) for m in sorted(members)]):
                out.append(e)
        return out


# -- in memory (tests and the stand-in) --------------------------------------------


@dataclass
class MemoryRoomMemory:
    """Entries by room; whether the actor is a member the rules check before."""

    _entries: dict[str, list[RoomEntry]] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def add(self, actor: str, entry: RoomEntry, *, limit: int) -> bool:
        del actor
        kept = self._entries.setdefault(entry.room, [])
        if any(e.id == entry.id for e in kept):
            return True
        if len(kept) >= limit:
            return False
        kept.insert(0, entry)
        return True

    async def entries(self, room_id: str, viewer: str) -> list[RoomEntry]:
        del viewer
        return list(self._entries.get(room_id, []))

    async def change(
        self, room_id: str, actor: str, entry_id: str, *, text: str, version: int, at: int
    ) -> RoomEntry | None:
        kept = self._entries.get(room_id, [])
        for i, e in enumerate(kept):
            if e.id == entry_id and e.version == version:
                kept[i] = replace(
                    e, text=text, changed_by=actor, changed_at=at, version=e.version + 1
                )
                return kept[i]
        return None

    async def delete(self, room_id: str, actor: str, entry_id: str) -> bool:
        del actor
        kept = self._entries.get(room_id, [])
        before = len(kept)
        kept[:] = [e for e in kept if e.id != entry_id]
        return len(kept) < before
