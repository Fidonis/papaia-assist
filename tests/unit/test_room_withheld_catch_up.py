"""The note on withheld content and catching up in a group room (F-ASS-20, F-ASS-22; ADR 0057).

The note is kept for the asker alone, beside the answer and never in it: the
stored room line, the lines of every other member, the model context, the
export and the catch-up stay the same with and without it (ASS-24). Catching
up sends the model only lines with an id that the person may see, after her
read mark and after she joined; every statement needs evidence from exactly
those lines (ASS-25).
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import pytest

from app.core.group_rooms import (
    CATCH_UP_LIMIT,
    CATCH_UP_LINES,
    CATCH_UP_WINDOW_S,
    CatchUpError,
    CatchUpLimit,
    GroupRooms,
    MemoryRoomStore,
    RoomError,
    export_lines,
    kept_statements,
    model_lines,
)
from app.core.platform_tools import RoomContext
from app.core.turn import WITHHELD_PART
from app.services.gate_rooms import room_result

CANARY = "KANARIE-7f3c"


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000

    def __call__(self) -> int:
        return self.now


async def _room(g: GroupRooms, *people: str) -> str:
    room = await g.create("anna", "Anna", "Projekt Nord")
    for p in people:
        await g.add(room.id, "anna", p, p.title())
    return room.id


def _key(ask: Any, part: str) -> str:
    key = ask.key(part)
    assert key in ask.delivery_keys()
    return str(key)


async def _answered(g: GroupRooms, rid: str, *, withheld: bool, text: str = "Antwort") -> Any:
    ask = await g.ask(rid, "anna", "Was steht im Vertrag?", f"q-{withheld}-{text}")
    out = await g.release(rid, _key(ask, "answer"), text)
    assert out.kind == "sent"
    if withheld:
        note = await g.release(rid, _key(ask, WITHHELD_PART), "ignored by the channel")
        assert note.kind == "notice"
    return ask


# -- the note on withheld content (ASS-24) -------------------------------------------


@pytest.mark.req("SE-10", "SE-12")
def test_only_the_asker_sees_the_note_and_the_room_line_does_not_carry_it() -> None:
    # ASS-24-A1: anna asks in a room with ben and cem; D-ab is withheld for cem.
    store = MemoryRoomStore()
    g = GroupRooms(store)

    async def go() -> None:
        rid = await _room(g, "ben", "cem")
        await _answered(g, rid, withheld=True)
        anna = await g.view(rid, "anna")
        assert [s.sender for s in anna] == ["person", "assistant", "notice"]
        assert anna[2].seq == anna[1].seq
        for p in ("ben", "cem"):
            assert [s.sender for s in await g.view(rid, p)] == ["person", "assistant"]
        stored = await store.lines(rid, "anna")
        assert [ln.text for ln in stored] == ["Was steht im Vertrag?", "Antwort"]

    run(go())


@pytest.mark.req("SE-10", "SE-12")
def test_the_room_line_for_another_member_is_the_same_with_and_without_the_note() -> None:
    # ASS-24-A2: two runs, once with and once without withheld hits.
    async def lines_for_cem(withheld: bool) -> list[Any]:  # noqa: FBT001 - the run's case
        g = GroupRooms(MemoryRoomStore(), clock=Clock())
        rid = await _room(g, "ben", "cem")
        await _answered(g, rid, withheld=withheld)
        return [
            (s.seq, s.sender, s.author, s.text, s.at, s.asked_by, s.placeholder)
            for s in await g.view(rid, "cem")
        ]

    assert run(lines_for_cem(True)) == run(lines_for_cem(False))


@pytest.mark.req("SE-12")
def test_the_note_reaches_neither_model_context_nor_export_nor_a_later_member() -> None:
    # ASS-24-A6, A7: never in the model request, the history of others or the export.
    store = MemoryRoomStore()
    g = GroupRooms(store)

    async def go() -> None:
        rid = await _room(g, "ben", "cem")
        await _answered(g, rid, withheld=True)
        await g.add(rid, "anna", "dora", "Dora")
        assert all(s.sender != "notice" for s in await g.view(rid, "dora"))
        lines = await store.lines(rid, "anna")
        room = await g.visible(rid, "anna")
        assert len(model_lines(lines, room.member_ids)) == 1  # the question; dora is new
        assert [ln.text for ln in export_lines(lines, "anna")] == [
            "Was steht im Vertrag?",
            "Antwort",
        ]

    run(go())


@pytest.mark.req("SE-10")
def test_a_note_of_a_round_that_was_computed_again_is_not_kept() -> None:
    g = GroupRooms(MemoryRoomStore())

    async def go() -> None:
        rid = await _room(g, "ben")
        ask = await g.ask(rid, "anna", "Frage", "q1")
        # The note before any answer of the round: nothing to stand under.
        assert (await g.release(rid, _key(ask, WITHHELD_PART), "x")).kind == "stale"
        await g.add(rid, "anna", "cem", "Cem")
        again = await g.release(rid, _key(ask, "answer"), "Antwort")
        assert again.kind == "again"
        # A late note of the first round: its members are gone.
        assert (await g.release(rid, _key(ask, WITHHELD_PART), "x")).kind == "stale"
        assert all(s.sender != "notice" for s in await g.view(rid, "anna"))

    run(go())


@pytest.mark.req("SE-10", "AR-10")
def test_only_the_asker_may_ask_for_the_full_answer_of_a_note() -> None:
    g = GroupRooms(MemoryRoomStore())

    async def go() -> None:
        rid = await _room(g, "ben", "cem")
        await _answered(g, rid, withheld=True)
        seq = (await g.view(rid, "anna"))[1].seq
        room, question = await g.private_question(rid, "anna", seq)
        assert (room.name, question.text) == ("Projekt Nord", "Was steht im Vertrag?")
        assert question.seq == seq - 1
        for who, at in (("ben", seq), ("cem", seq), ("anna", seq - 1), ("dora", seq)):
            with pytest.raises(RoomError) as err:
                await g.private_question(rid, who, at)
            assert err.value.code == "ASSIST-ROOM-UNKNOWN"

    run(go())


@pytest.mark.req("SE-12")
@pytest.mark.parametrize("withheld", [1, 2, 50])
def test_the_gate_says_withheld_the_same_way_for_one_two_or_fifty_hits(withheld: int) -> None:
    # ASS-24-A5: no count leaves the gate; the note can only be the same sentence.
    kept = {"type": "document", "id": "D-alle"}
    hidden = [{"type": "document", "id": f"D-{CANARY}-{i}"} for i in range(withheld)]
    result = {"structuredContent": {"items": [kept, *hidden]}}

    async def check(member: str, asked: tuple[tuple[str, str], ...]) -> frozenset[Any]:
        del member
        return frozenset({("document", "D-alle")}) & frozenset(asked)

    class Op:
        rights_check = "server_and_check_access"

    room = RoomContext("group", ("cem",), count=2)
    out = run(room_result(result, room, Op(), check))
    assert out is not None and out.withheld and CANARY not in out.text
    assert (out.text, out.room_safe, out.procedure) == (
        '{"items": [{"type": "document", "id": "D-alle"}]}',
        True,
        "check_access",
    )


# -- catching up (ASS-25) ------------------------------------------------------------


class Summary:
    """The script model behind the core: statements as given, the request kept."""

    def __init__(self, answer: object = None, *, error: bool = False) -> None:
        self.answer, self.error = answer, error
        self.asked: list[list[dict[str, str]]] = []

    async def __call__(self, lines: list[dict[str, str]]) -> object:
        self.asked.append(lines)
        if self.error:
            raise CatchUpError("ASSIST-ROOM-CATCHUP-DOWN")
        return self.answer


def _forty(g: GroupRooms, rid: str, clock: Clock) -> Coroutine[Any, Any, list[int]]:
    async def go() -> list[int]:
        seqs = []
        for i in range(1, 41):
            clock.now += 1
            seqs.append(
                (await g.say(rid, "anna" if i % 2 else "cem", f"Nachricht {i}", f"k{i}")).seq
            )
            if i == 25:  # noqa: PLR2004 - ben was last here at message 25
                await g.opened(rid, "ben")
        return seqs

    return go()


@pytest.mark.req("FA-05", "SE-10")
def test_five_statements_each_with_a_message_of_the_room_are_shown() -> None:
    # ASS-25-A1
    clock = Clock()
    g = GroupRooms(MemoryRoomStore(), clock=clock)

    async def go() -> None:
        rid = await _room(g, "ben", "cem")
        seqs = await _forty(g, rid, clock)
        await g.opened(rid, "ben")
        model = Summary(
            {
                "aussagen": [
                    {"text": f"Aussage {i}", "belege": [str(seqs[30 + i])]} for i in range(5)
                ]
            }
        )
        out = await g.catch_up(rid, "ben", model)
        assert [(s.text, s.refs) for s in out.statements] == [
            (f"Aussage {i}", (seqs[30 + i],)) for i in range(5)
        ]

    run(go())


@pytest.mark.req("FA-05", "SE-10")
def test_the_model_gets_only_lines_after_the_read_mark() -> None:
    # ASS-25-A4: ben was not in the room since message 25.
    clock = Clock()
    g = GroupRooms(MemoryRoomStore(), clock=clock)

    async def go() -> None:
        rid = await _room(g, "ben", "cem")
        seqs = await _forty(g, rid, clock)
        await g.opened(rid, "ben")
        model = Summary({"aussagen": []})
        await g.catch_up(rid, "ben", model)
        [asked] = model.asked
        assert [x["id"] for x in asked] == [str(s) for s in seqs[25:]]
        assert asked[0] == {"id": str(seqs[25]), "author": "Cem", "text": "Nachricht 26"}

    run(go())


@pytest.mark.req("FA-05", "SE-10", "SE-12")
def test_an_answer_outside_the_persons_stamp_is_not_in_the_request() -> None:
    # ASS-25-A3: an answer computed before cem joined; cem catches up.
    clock = Clock()
    g = GroupRooms(MemoryRoomStore(), clock=clock)

    async def go() -> None:
        rid = await _room(g, "ben")
        ask = await g.ask(rid, "anna", "Frage", "q1")
        await g.release(rid, _key(ask, "answer"), f"Antwort mit {CANARY}")
        # Same second: the join leaves the lines in; only the stamp keeps the answer out.
        await g.add(rid, "anna", "cem", "Cem")
        await g.say(rid, "ben", "Danach", "k2")
        model = Summary({"aussagen": []})
        await g.catch_up(rid, "cem", model)
        assert [x["text"] for x in model.asked[0]] == ["Frage", "Danach"]
        assert CANARY not in str(model.asked)

    run(go())


@pytest.mark.req("FA-05", "SE-12")
def test_statements_without_evidence_or_with_evidence_outside_the_request_are_dropped() -> None:
    # ASS-25-A2: six statements, one without evidence, one with a line of another room.
    allowed = {"11", "12", "13", "14"}
    raw = {
        "aussagen": [
            {"text": "Eins", "belege": ["11"]},
            {"text": "Zwei", "belege": ["12", "13"]},
            {"text": "Ohne Beleg", "belege": []},
            {"text": "Drei", "belege": ["13"]},
            {"text": "Anderer Raum", "belege": ["999"]},
            {"text": "Vier", "belege": ["14"]},
        ]
    }
    assert [s.text for s in kept_statements(raw, allowed)] == ["Eins", "Zwei", "Drei", "Vier"]
    bad: object
    for bad in (None, [], {"aussagen": "x"}, {"aussagen": [{"text": 1, "belege": ["11"]}]}):
        assert kept_statements(bad, allowed) == []
    too_long = {"aussagen": [{"text": "x" * 301, "belege": ["11"]}]}
    many_refs = {"aussagen": [{"text": "x", "belege": ["11"] * 6}]}
    assert kept_statements(too_long, allowed) == kept_statements(many_refs, allowed) == []
    nine = {"aussagen": [{"text": str(i), "belege": ["11"]} for i in range(9)]}
    assert len(kept_statements(nine, allowed)) == 8  # noqa: PLR2004 - at most eight


@pytest.mark.req("FA-05", "FA-11")
def test_without_the_model_the_read_mark_stays_and_with_it_it_moves() -> None:
    clock = Clock()
    g = GroupRooms(MemoryRoomStore(), clock=clock)

    async def go() -> None:
        rid = await _room(g, "ben")
        await g.say(rid, "anna", "Eins", "k1")
        await g.opened(rid, "ben")
        await g.say(rid, "anna", "Zwei", "k2")
        await g.opened(rid, "ben")
        with pytest.raises(CatchUpError):
            await g.catch_up(rid, "ben", Summary(error=True))
        model = Summary({"aussagen": []})
        await g.catch_up(rid, "ben", model)
        assert [x["text"] for x in model.asked[0]] == ["Zwei"]
        # Caught up: nothing is asked again.
        empty = Summary({"aussagen": []})
        assert (await g.catch_up(rid, "ben", empty)).lines == 0 and empty.asked == []

    run(go())


@pytest.mark.req("FA-05")
def test_at_most_the_latest_two_hundred_lines_go_to_the_model() -> None:
    clock = Clock()
    g = GroupRooms(MemoryRoomStore(), clock=clock)

    async def go() -> None:
        rid = await _room(g, "ben")
        for i in range(CATCH_UP_LINES + 5):
            await g.say(rid, "anna", f"N{i}", f"k{i}")
        model = Summary({"aussagen": []})
        out = await g.catch_up(rid, "ben", model)
        assert out.lines == CATCH_UP_LINES and model.asked[0][0]["text"] == "N5"

    run(go())


@pytest.mark.req("SE-10", "AR-10")
def test_who_is_no_member_cannot_catch_up() -> None:
    g = GroupRooms(MemoryRoomStore())

    async def go() -> None:
        rid = await _room(g, "ben")
        with pytest.raises(RoomError):
            await g.catch_up(rid, "dora", Summary({"aussagen": []}))

    run(go())


@pytest.mark.req("NF-09")
def test_the_catch_up_limit_counts_per_person_and_room_and_forgets_after_its_window() -> None:
    now = [0.0]
    limit = CatchUpLimit(clock=lambda: now[0])
    assert all(limit.take("ben", "r1") for _ in range(CATCH_UP_LIMIT))
    assert not limit.take("ben", "r1")
    assert limit.take("cem", "r1") and limit.take("ben", "r2")
    now[0] = CATCH_UP_WINDOW_S - 1
    assert not limit.take("ben", "r1")
    now[0] = CATCH_UP_WINDOW_S + 1
    assert limit.take("ben", "r1")
