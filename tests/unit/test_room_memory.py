"""Room memory (F-ASS-21, ASS-26; d&a 2.3 and 2.4; ADR 0058).

An entry of a room carries the label `raum:<id>` and its evidence; every
member sees, changes and deletes it, and each change names who made it. On
every use the member list of that moment counts: whoever left sees nothing and
the entry never reaches a model request outside the room. An entry with a
source is locked, without text, for a member who may not open the source and
is not used in the room while that member is present.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import pytest

from app.channels.codec import DirectRoom, encode_event, event_memory
from app.channels.contract import ChannelEvent
from app.core.delivery import Ref
from app.core.group_rooms import GroupRooms, MemoryRoomStore, RoomError
from app.core.room_memory import ENTRIES_MAX, MemoryRoomMemory, RoomMemory

D_AB = Ref("paperless", "document", "d-ab")


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000

    def __call__(self) -> int:
        return self.now


class Sources:
    """`check_access` as the delivery's check sees it: D-ab only for anna and ben."""

    def __init__(self) -> None:
        self.allowed = {("anna", D_AB), ("ben", D_AB)}

    async def link(self, person: str, ref: Ref) -> str | None:
        return (
            f"https://archive.example.org/{ref.resource_id}"
            if (person, ref) in self.allowed
            else None
        )


def setup() -> tuple[GroupRooms, RoomMemory, Clock]:
    clock = Clock()
    rooms = GroupRooms(MemoryRoomStore(), clock=clock)
    return rooms, RoomMemory(rooms, MemoryRoomMemory(), refs=Sources(), clock=clock), clock


async def _room(rooms: GroupRooms, *people: str) -> str:
    room = await rooms.create("anna", "Anna", "Projekt Nord")
    for p in people:
        await rooms.add(room.id, "anna", p, p.title())
    return room.id


@pytest.mark.req("FA-52", "AR-10")
def test_an_entry_of_the_room_carries_its_label_and_evidence_and_every_member_manages_it() -> None:
    async def go() -> None:
        rooms, memory, clock = setup()
        rid = await _room(rooms, "ben")
        line = await rooms.say(rid, "anna", "Abnahme am Freitag um 10 Uhr", "k1")
        entry = await memory.remember(rid, "anna", "Abnahme Freitag 10 Uhr", origin_seq=line.seq)
        assert entry.label == f"raum:{rid}"
        assert (entry.created_by, entry.created_at, entry.origin_seq) == (
            "anna",
            clock.now,
            line.seq,
        )
        for who in ("anna", "ben"):
            [shown] = await memory.view(rid, who)
            assert (shown.text, shown.locked, shown.label) == (entry.text, False, entry.label)
        clock.now += 60
        changed = await memory.change(rid, "ben", entry.id, "Abnahme Freitag 11 Uhr", 1)
        assert (changed.changed_by, changed.changed_at, changed.version) == ("ben", clock.now, 2)
        [seen] = await memory.view(rid, "anna")
        assert (seen.text, seen.changed_by) == ("Abnahme Freitag 11 Uhr", "ben")
        with pytest.raises(RoomError) as stale:
            await memory.change(rid, "anna", entry.id, "alt", 1)
        assert stale.value.code == "ASSIST-ROOM-MEMORY-CHANGED"
        await memory.forget(rid, "anna", entry.id)
        assert await memory.view(rid, "ben") == []

    run(go())


@pytest.mark.req("FA-54", "AR-10")
def test_a_former_member_has_no_access_and_the_entry_stays_for_the_others() -> None:
    async def go() -> None:
        rooms, memory, _ = setup()
        rid = await _room(rooms, "ben")
        entry = await memory.remember(rid, "anna", "Inhalt X")
        await rooms.remove(rid, "ben", "ben")
        for call in (
            memory.view(rid, "ben"),
            memory.change(rid, "ben", entry.id, "neu", 1),
            memory.forget(rid, "ben", entry.id),
            memory.remember(rid, "ben", "noch etwas"),
            memory.for_model(rid, "ben", frozenset({"ben"})),
        ):
            with pytest.raises(RoomError) as gone:
                await call
            assert gone.value.code == "ASSIST-ROOM-UNKNOWN"
        # Leaving changes nothing about the entry, only who sees it.
        assert [e.text for e in await memory.view(rid, "anna")] == ["Inhalt X"]

    run(go())


@pytest.mark.req("FA-54")
def test_room_memory_reaches_the_core_only_with_a_question_of_the_room() -> None:
    room_event = ChannelEvent(
        "web", "room:" + "a" * 32, "ben", "ben", "message", "m1", "Was war X?", direct=False
    )
    ce = encode_event(room_event, source="web", members=("anna", "ben"), dm=None, memory=("X",))
    assert event_memory(ce) == ("X",)
    # A direct conversation never carries an entry of a room, whatever the event says.
    direct = ChannelEvent(
        "web", "web:ben", "ben", "ben", "message", "m2", "Was war X?", direct=True
    )
    ce = encode_event(
        direct, source="web", members=("ben",), dm=DirectRoom("web:ben", ("ben",)), memory=("X",)
    )
    assert event_memory(ce) == ()
    other = ChannelEvent("web", "!r:example.org", "ben", "ben", "message", "m3", "X?", direct=False)
    assert (
        event_memory(encode_event(other, source="m", members=("ben",), dm=None, memory=("X",)))
        == ()
    )
    bad = encode_event(room_event, source="web", members=("anna", "ben"), dm=None)
    bad["data"]["room_memory"] = ["x" * 2001]
    assert event_memory(bad) == ()


@pytest.mark.req("FA-54", "NF-05", "SE-11")
def test_an_entry_with_a_source_is_locked_for_a_newcomer_and_not_used_while_she_is_present() -> (
    None
):
    async def go() -> None:
        rooms, memory, _ = setup()
        rid = await _room(rooms, "ben")
        plain = await memory.remember(rid, "anna", "Treffpunkt Halle 3")
        sourced = await memory.remember(rid, "anna", "Angebot laut D-ab", refs=(D_AB,))
        both = frozenset({"anna", "ben"})
        assert await memory.for_model(rid, "anna", both) == (sourced.text, plain.text)
        await rooms.add(rid, "anna", "cem", "Cem")
        shown = {e.id: e for e in await memory.view(rid, "cem")}
        assert shown[plain.id].text == plain.text
        assert shown[sourced.id].locked
        assert shown[sourced.id].text == ""
        with pytest.raises(RoomError) as locked:
            await memory.change(rid, "cem", sourced.id, "anders", 1)
        assert locked.value.code == "ASSIST-ROOM-MEMORY-LOCKED"
        # For anna nothing changes in the view, but the room no longer uses it.
        assert not {e.id: e for e in await memory.view(rid, "anna")}[sourced.id].locked
        three = frozenset({"anna", "ben", "cem"})
        assert await memory.for_model(rid, "anna", three) == (plain.text,)
        await rooms.remove(rid, "anna", "cem")
        assert await memory.for_model(rid, "anna", both) == (sourced.text, plain.text)

    run(go())


@pytest.mark.req("FA-52")
def test_input_is_checked_at_the_boundary() -> None:
    async def go() -> None:
        rooms, memory, _ = setup()
        rid = await _room(rooms, "ben")
        other = await _room(rooms, "cem")
        foreign = await rooms.say(other, "anna", "im anderen Raum", "k2")
        cases = [
            (memory.remember(rid, "anna", "   "), "ASSIST-ROOM-MEMORY-TEXT"),
            (memory.remember(rid, "anna", "x" * 2001), "ASSIST-ROOM-MEMORY-TEXT"),
            (memory.remember(rid, "anna", "a\x00b"), "ASSIST-ROOM-MEMORY-TEXT"),
            (memory.remember(rid, "anna", "x", refs=(D_AB,) * 4), "ASSIST-ROOM-MEMORY-TEXT"),
            (
                memory.remember(rid, "anna", "x", origin_seq=foreign.seq),
                "ASSIST-ROOM-MEMORY-ORIGIN",
            ),
            (memory.forget(rid, "anna", "nope"), "ASSIST-ROOM-MEMORY-UNKNOWN"),
            (memory.view("not-a-room", "anna"), "ASSIST-ROOM-UNKNOWN"),
        ]
        for call, code in cases:
            with pytest.raises(RoomError) as refused:
                await call
            assert refused.value.code == code
        for i in range(ENTRIES_MAX):
            await memory.remember(rid, "anna", f"Eintrag {i}")
        with pytest.raises(RoomError) as full:
            await memory.remember(rid, "anna", "einer zu viel")
        assert full.value.code == "ASSIST-ROOM-MEMORY-FULL"

    run(go())
