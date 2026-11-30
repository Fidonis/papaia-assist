"""Room criteria with the script model and the gate's rights check (ASS-07, ASS-24, ASS-25).

The room: anna, ben and cem. D-ab is open to anna and ben, D-a to anna only,
D-pub to everyone. A read with a person's token returns only what that
person may see; in a group room the gate keeps the hits every further member
may see (`check_access` per member). One test per criterion, named in its
docstring; persons and markers are synthetic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import pytest

from app.core.content import DataClass
from app.core.group_rooms import GroupRooms, MemoryRoomStore, export_lines
from app.core.memory import PERSONAL, SOURCE, MemoryEntry, SourceRef
from app.core.memory_select import room_entries
from app.core.platform_tools import RoomContext
from app.core.turn import WITHHELD_PART
from app.services.gate_rooms import room_result

AT = 1_800_000_000
D_AB = SourceRef("paperless", "document", "d-ab", DataClass.INTERNAL)
D_A = SourceRef("paperless", "document", "d-a", DataClass.INTERNAL)
# Who may read which document of the archive.
READS = {
    "anna": {"d-ab", "d-a", "d-pub"},
    "ben": {"d-ab", "d-pub"},
    "cem": {"d-pub"},
    "dora": {"d-ab", "d-pub"},
}


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def _entry(content: str, *refs: SourceRef, at: int = AT) -> MemoryEntry:
    label = SOURCE if refs else PERSONAL
    return MemoryEntry(
        "anna",
        content,
        "fact",
        "web:anna",
        "m1",
        at,
        label,
        True,
        at + 86_400,
        False,
        source_refs=refs,
        created_at=at,
    )


async def _sees(member: str, ref: SourceRef) -> bool:
    return ref.resource_id in READS[member]


ENTRIES = [(1, _entry("MARKE-G-P Kaffee schwarz.")), (2, _entry("MARKE-G-AB Frist 3.12.", D_AB))]


# -- ASS-07 the person's entries in a group room -------------------------------------


@pytest.mark.req("FA-54", "SE-11")
def test_ass_07_a2_with_cem_present_neither_entry_goes_into_the_room() -> None:
    """ASS-07-A2: room with anna, ben, cem: MARKE-G-P and MARKE-G-AB both stay out."""
    used = run(room_entries(ENTRIES, {"anna", "ben", "cem"}, _sees))
    assert used == []


@pytest.mark.req("FA-54", "SE-11")
def test_ass_07_a3_with_anna_and_ben_only_the_entry_with_d_ab_goes_into_the_room() -> None:
    """ASS-07-A3: room with anna and ben: MARKE-G-AB goes, MARKE-G-P never in a group room."""
    used = run(room_entries(ENTRIES, {"anna", "ben"}, _sees))
    assert [e.content for _, e in used] == ["MARKE-G-AB Frist 3.12."]


@pytest.mark.req("FA-54")
def test_a_failing_check_and_a_blocked_entry_keep_an_entry_out_of_the_room() -> None:
    async def broken(member: str, ref: SourceRef) -> bool:
        raise OSError("gate away")

    assert run(room_entries(ENTRIES, {"anna", "ben"}, broken)) == []
    from dataclasses import replace  # noqa: PLC0415

    blocked = [(2, replace(ENTRIES[1][1], state="gesperrt"))]
    assert run(room_entries(blocked, {"anna", "ben"}, _sees)) == []
    assert run(room_entries(ENTRIES, set(), _sees)) == []
    with pytest.raises(ValueError, match="1 to"):
        run(room_entries(ENTRIES, {"anna"}, _sees, limit=0))


@pytest.mark.req("FA-54")
def test_entries_for_the_room_are_newest_first_and_at_most_the_limit() -> None:
    many = [(i, _entry(f"MARKE-{i}", D_AB, at=AT + i)) for i in range(1, 6)]
    used = run(room_entries(many, {"anna", "ben"}, _sees, limit=3))
    assert [i for i, _ in used] == [5, 4, 3]


# -- ASS-24 the note on withheld hits, from the other members' side --------------------


class Op:
    rights_check = "server_and_check_access"


def _server(person: str) -> dict[str, Any]:
    """The archive's answer to a search with the person's own token: only what she sees."""
    items = [{"type": "document", "id": d} for d in ("d-ab", "d-a", "d-pub") if d in READS[person]]
    return {"structuredContent": {"items": items}}


class Checks:
    """`check_access` of each further member, recording what was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, tuple[tuple[str, str], ...]]] = []

    async def __call__(
        self, member: str, asked: tuple[tuple[str, str], ...]
    ) -> frozenset[tuple[str, str]]:
        self.asked.append((member, asked))
        return frozenset(r for r in asked if r[1] in READS[member])


def _room_read(asker: str, members: tuple[str, ...]) -> tuple[Any, Checks]:
    others = tuple(m for m in members if m != asker)
    checks = Checks()
    room = RoomContext("group", others, count=len(members))
    return run(room_result(_server(asker), room, Op(), checks)), checks


@pytest.mark.req("SE-10", "SE-12")
def test_ass_24_a3_bens_note_comes_only_from_hits_ben_sees_and_never_names_d_a() -> None:
    """ASS-24-A3: ben asks; D-ab is held back for cem; D-a is never asked, never noted."""
    out, checks = _room_read("ben", ("anna", "ben", "cem"))
    assert out.withheld  # D-ab, which ben sees himself, is not for cem
    assert out.text == '{"items": [{"type": "document", "id": "d-pub"}]}'
    asked = {rid for _, resources in checks.asked for _, rid in resources}
    assert "d-a" not in asked and asked <= READS["ben"]
    assert "d-a" not in out.text and "d-ab" not in out.text


@pytest.mark.req("SE-10", "SE-12")
def test_ass_24_a4_cem_gets_no_note_and_the_same_answer_as_without_d_ab_and_d_a() -> None:
    """ASS-24-A4: cem asks: no note; the same share as in a stack without D-ab and D-a."""
    out, _ = _room_read("cem", ("anna", "ben", "cem"))
    assert not out.withheld

    async def nothing_hidden(
        member: str, asked: tuple[tuple[str, str], ...]
    ) -> frozenset[tuple[str, str]]:
        return frozenset(asked)

    # The stack without D-ab and D-a: the archive holds only D-pub.
    only_pub = {"structuredContent": {"items": [{"type": "document", "id": "d-pub"}]}}
    room = RoomContext("group", ("anna", "ben"), count=3)
    bare = run(room_result(only_pub, room, Op(), nothing_hidden))
    assert bare is not None
    assert (out.text, out.withheld, out.room_safe) == (bare.text, bare.withheld, bare.room_safe)


async def _answered_with_note(g: GroupRooms, rid: str) -> None:
    ask = await g.ask(rid, "anna", "Was steht im Vertrag?", "q-1")
    assert (await g.release(rid, ask.key("answer"), "Antwort ohne D-ab")).kind == "sent"
    assert (await g.release(rid, ask.key(WITHHELD_PART), "x")).kind == "notice"


class Summary:
    def __init__(self, answer: object) -> None:
        self.answer = answer
        self.asked: list[list[dict[str, str]]] = []

    async def __call__(self, lines: list[dict[str, str]]) -> object:
        self.asked.append(lines)
        return self.answer


@pytest.mark.req("SE-12")
def test_ass_24_a7_neither_catching_up_nor_a_new_member_learns_of_the_withheld_hits() -> None:
    """ASS-24-A7: after the note for anna, cem catches up and dora joins: no trace of it."""
    store = MemoryRoomStore()
    g = GroupRooms(store)

    async def go() -> None:
        room = await g.create("anna", "Anna", "Projekt Nord")
        for p in ("ben", "cem"):
            await g.add(room.id, "anna", p, p.title())
        await _answered_with_note(g, room.id)
        seq = (await g.view(room.id, "anna"))[1].seq
        model = Summary(
            {"aussagen": [{"text": "Anna fragte nach dem Vertrag.", "belege": [str(seq)]}]}
        )
        out = await g.catch_up(room.id, "cem", model)
        [asked] = model.asked
        assert all(x["text"] in ("Was steht im Vertrag?", "Antwort ohne D-ab") for x in asked)
        assert len(asked) == 2  # the question and the answer; the note is no line
        assert [s.text for s in out.statements] == ["Anna fragte nach dem Vertrag."]
        await g.add(room.id, "anna", "dora", "Dora")
        for viewer in ("cem", "dora"):
            assert all(s.sender != "notice" for s in await g.view(room.id, viewer))
        lines = await store.lines(room.id, "anna")
        assert [ln.text for ln in export_lines(lines, "cem")] == ["Antwort ohne D-ab"]

    run(go())


# -- ASS-25 the summary stays with the asker -----------------------------------------


@pytest.mark.req("FA-05", "SE-10")
def test_ass_25_a5_the_summary_is_shown_only_to_the_asker_and_stored_nowhere() -> None:
    """ASS-25-A5: no new line, nothing for the other members, nothing in the export."""
    store = MemoryRoomStore()
    g = GroupRooms(store)

    async def go() -> None:
        room = await g.create("anna", "Anna", "Projekt Nord")
        await g.add(room.id, "anna", "ben", "Ben")
        said = await g.say(room.id, "anna", "Abnahme am Freitag", "k1")
        before = {p: await g.view(room.id, p) for p in ("anna", "ben")}
        stored = await store.lines(room.id, "anna")
        model = Summary(
            {"aussagen": [{"text": "MARKE-Z Abnahme Freitag", "belege": [str(said.seq)]}]}
        )
        out = await g.catch_up(room.id, "ben", model)
        assert [s.text for s in out.statements] == ["MARKE-Z Abnahme Freitag"]
        assert await store.lines(room.id, "anna") == stored
        for p in ("anna", "ben"):
            assert await g.view(room.id, p) == before[p]
            lines = await store.lines(room.id, p)
            assert "MARKE-Z" not in str(export_lines(lines, p))

    run(go())
