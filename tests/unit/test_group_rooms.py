"""Group rooms of the chat window (F-ASS-17, F-ASS-19; sicherheit 2.4; ADR 0054).

Members, the audience stamp of every answer, the placeholder for whoever joined
later, what goes to the model, the export of one member, the deletion run and
the release of an answer under the room lock: the member list is read when the
question is asked and again right before the answer is kept; a change means the
answer is thrown away and computed again for the new members (ASS-23-A1).
"""

from __future__ import annotations

import asyncio
import random
import re
from collections.abc import Coroutine
from typing import Any

import pytest

from app.core.group_rooms import (
    MAX_ROUNDS,
    MEMBERS_MAX,
    PLACEHOLDER,
    GroupRooms,
    MemoryRoomStore,
    RoomError,
    Stamp,
    export_lines,
    model_lines,
)

D_AB = "[D-ab]"
D_ALLE = "[D-alle]"


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000

    def __call__(self) -> int:
        return self.now


def rooms() -> tuple[GroupRooms, Clock]:
    clock = Clock()
    return GroupRooms(MemoryRoomStore(), clock=clock), clock


async def _room_with(g: GroupRooms, *people: str) -> str:
    room = await g.create("anna", "Anna", "Projekt Nord")
    for p in people:
        await g.add(room.id, "anna", p, p.title())
    return room.id


@pytest.mark.req("SE-10")
def test_the_creator_adds_members_and_everyone_sees_room_and_member_list() -> None:
    # ASS-21-A1 (the room side): anna creates, adds ben and cem.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben", "cem")
        for p in ("anna", "ben", "cem"):
            room = await g.visible(rid, p)
            assert [m.person for m in room.members] == ["anna", "ben", "cem"]
            assert [r.id for r in await g.rooms_of(p)] == [rid]
        line = await g.say(rid, "anna", "Guten Morgen", "k1")
        assert line is not None
        for p in ("ben", "cem"):
            assert [s.text for s in await g.view(rid, p)] == ["Guten Morgen"]

    run(go())


@pytest.mark.req("SE-10", "AR-10")
def test_a_non_member_gets_the_same_answer_as_for_a_room_that_does_not_exist() -> None:
    # ASS-21-A3: dora is no member.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        for call in (
            g.visible(rid, "dora"),
            g.view(rid, "dora"),
            g.say(rid, "dora", "Hallo", "k"),
            g.add(rid, "dora", "erik", "Erik"),
            g.visible("0" * 32, "dora"),
        ):
            with pytest.raises(RoomError) as exc:
                await call
            assert exc.value.code == "ASSIST-ROOM-UNKNOWN"
        assert await g.rooms_of("dora") == []

    run(go())


@pytest.mark.req("SE-10")
def test_a_member_leaves_and_a_manager_removes_another() -> None:
    # ASS-21-A4: cem leaves; anna removes ben; only anna is left.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben", "cem")
        with pytest.raises(RoomError) as exc:
            await g.remove(rid, "cem", "ben")  # no manager
        assert exc.value.code == "ASSIST-ROOM-MANAGER"
        await g.remove(rid, "cem", "cem")
        await g.remove(rid, "anna", "ben")
        assert [m.person for m in (await g.visible(rid, "anna")).members] == ["anna"]
        for gone in ("ben", "cem"):
            assert await g.rooms_of(gone) == []
            with pytest.raises(RoomError):
                await g.visible(rid, gone)

    run(go())


@pytest.mark.req("SE-10")
def test_name_and_member_limits_hold() -> None:
    g, _ = rooms()

    async def go() -> None:
        for bad in ("", " ", "x" * 81):
            with pytest.raises(RoomError) as exc:
                await g.create("anna", "Anna", bad)
            assert exc.value.code == "ASSIST-ROOM-NAME"
        rid = await _room_with(g, *(f"p{i:02d}" for i in range(MEMBERS_MAX - 1)))
        with pytest.raises(RoomError) as exc:
            await g.add(rid, "anna", "late", "Late")
        assert exc.value.code == "ASSIST-ROOM-FULL"
        with pytest.raises(RoomError) as exc:
            await g.add(rid, "anna", "p00", "P00")
        assert exc.value.code == "ASSIST-ROOM-MEMBER"

    run(go())


async def _answer(g: GroupRooms, rid: str, asker: str, text: str) -> None:
    ask = await g.ask(rid, asker, "Was steht in D-ab?", f"q-{text}")
    out = await g.release(rid, ask.delivery_keys()[0], text)
    assert out.kind == "sent", out


@pytest.mark.req("SE-10", "SE-12")
def test_a_later_member_sees_the_placeholder_instead_of_an_earlier_answer() -> None:
    # ASS-23-A2 and ASS-23-A6: the placeholder stands at every answer whose stamp
    # does not cover cem, with the same wording and no time of a source; human
    # lines are not filtered.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        await _answer(g, rid, "anna", f"Laut {D_AB} gilt Frist A.")
        await _answer(g, rid, "ben", f"Laut {D_AB} gilt Frist B.")
        await g.add(rid, "anna", "cem", "Cem")
        seen = await g.view(rid, "cem")
        answers = [s for s in seen if s.sender == "assistant"]
        assert [s.text for s in answers] == [PLACEHOLDER, PLACEHOLDER]
        assert all(s.placeholder for s in answers)
        assert not any(D_AB in s.text for s in seen)
        # The questions people wrote are shown to cem (not filtered, ISB-B21).
        assert [s.text for s in seen if s.sender == "person"] == ["Was steht in D-ab?"] * 2
        assert [s.text for s in await g.view(rid, "ben") if s.sender == "assistant"] == [
            f"Laut {D_AB} gilt Frist A.",
            f"Laut {D_AB} gilt Frist B.",
        ]

    run(go())


@pytest.mark.req("SE-11")
def test_only_lines_whose_stamp_covers_every_current_member_reach_the_model() -> None:
    # ASS-23-A3: cem asks a follow-up; the earlier answer with D-ab stays out.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        await _answer(g, rid, "anna", f"Laut {D_AB} gilt Frist A.")
        await g.add(rid, "anna", "cem", "Cem")
        await g.ask(rid, "cem", "Und was gilt jetzt?", "q-cem")
        context = await g.context(rid, "cem")
        assert not any(D_AB in line.text for line in context)
        assert [line.text for line in context] == ["Was steht in D-ab?", "Und was gilt jetzt?"]

    run(go())


@pytest.mark.req("SE-10")
def test_after_cem_leaves_new_answers_may_carry_d_ab_and_placeholders_stay() -> None:
    # ASS-23-A4: cem leaves, anna asks after D-ab; earlier placeholders stay.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        await _answer(g, rid, "anna", f"Alt {D_AB}.")
        await g.add(rid, "anna", "cem", "Cem")
        await _answer(g, rid, "anna", f"Neu {D_ALLE}.")
        await g.remove(rid, "cem", "cem")
        await _answer(g, rid, "anna", f"Wieder {D_AB}.")
        await g.add(rid, "anna", "cem", "Cem")
        texts = [s.text for s in await g.view(rid, "cem") if s.sender == "assistant"]
        # Cem was a member for the middle answer only.
        assert texts == [PLACEHOLDER, f"Neu {D_ALLE}.", PLACEHOLDER]

    run(go())


@pytest.mark.req("DS-06", "DS-08")
def test_the_export_of_a_member_holds_own_lines_and_answers_in_own_stamp_only() -> None:
    # ASS-09-A4: ben exports; nothing of anna, no answer outside his stamp.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g)
        await _answer(g, rid, "anna", f"Nur Anna {D_AB}.")
        await g.add(rid, "anna", "ben", "Ben")
        await g.say(rid, "ben", "Hallo zusammen", "b1")
        await _answer(g, rid, "anna", f"Beide {D_ALLE}.")
        lines = await g.store.lines(rid, "ben")
        out = export_lines(lines, "ben")
        assert [line.text for line in out] == ["Hallo zusammen", f"Beide {D_ALLE}."]
        assert not any(line.author == "anna" and line.sender == "person" for line in out)

    run(go())


@pytest.mark.req("DS-05")
def test_the_deletion_run_removes_room_lines_older_than_the_period() -> None:
    # ASS-21-A5.
    g, clock = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        await g.say(rid, "anna", "alt", "k-old")
        clock.now += 40 * 86400
        await g.say(rid, "ben", "neu", "k-new")
        assert await g.purge(days=30) == 1
        assert [s.text for s in await g.view(rid, "anna")] == ["neu"]

    run(go())


def test_the_stamp_round_trips_without_content() -> None:
    stamp = Stamp(frozenset({"ben", "anna"}), 1_800_000_000, {"archive": "check_access"})
    data = stamp.to_json()
    assert data == {
        "members": ["anna", "ben"],
        "computed_at": 1_800_000_000,
        "procedure_per_source": {"archive": "check_access"},
    }
    assert Stamp.from_json(data) == stamp


def test_model_lines_and_export_are_pure() -> None:
    assert model_lines([], frozenset({"anna"})) == []
    assert export_lines([], "anna") == []


# -- release under the room lock (ASS-23-A1) ---------------------------------------


@pytest.mark.req("SE-10", "SE-12")
def test_a_member_joining_while_the_answer_is_computed_gets_no_answer_of_the_old_members() -> None:
    # Deterministic, with a breakpoint: the answer for anna and ben is held
    # until cem joined; it is thrown away and computed again for all three.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        ask = await g.ask(rid, "anna", "Was steht in D-ab?", "q1")
        assert ask.members == frozenset({"anna", "ben"})
        await g.add(rid, "anna", "cem", "Cem")
        out = await g.release(rid, ask.delivery_keys()[0], f"Laut {D_AB} gilt A.")
        assert out.kind == "again"
        assert out.ask is not None and out.ask.members == frozenset({"anna", "ben", "cem"})
        assert out.ask.round == 1
        # A late answer of the first round is no longer taken.
        assert (await g.release(rid, ask.delivery_keys()[0], f"{D_AB}")).kind == "stale"
        done = await g.release(rid, out.ask.delivery_keys()[0], f"Laut {D_ALLE} gilt A.")
        assert done.kind == "sent"
        seen = [s.text for s in await g.view(rid, "cem") if s.sender == "assistant"]
        assert seen == [f"Laut {D_ALLE} gilt A."]

    run(go())


@pytest.mark.req("SE-10")
def test_an_answer_is_dropped_after_the_last_round_or_when_the_asker_left() -> None:
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        ask = await g.ask(rid, "anna", "Frage", "q1")
        for i in range(MAX_ROUNDS - 1):
            await g.add(rid, "anna", f"x{i}", f"X{i}")
            out = await g.release(rid, ask.delivery_keys()[0], "Antwort")
            assert out.kind == "again" and out.ask is not None
            ask = out.ask
        await g.add(rid, "anna", "late", "Late")
        assert (await g.release(rid, ask.delivery_keys()[0], "Antwort")).kind == "dropped"

        ask = await g.ask(rid, "ben", "Frage", "q2")
        await g.remove(rid, "ben", "ben")
        assert (await g.release(rid, ask.delivery_keys()[0], "Antwort")).kind == "dropped"
        assert not any(s.sender == "assistant" for s in await g.view(rid, "anna"))

    run(go())


async def _one_race(seed: int) -> list[str]:
    """One question of anna about D-ab while cem joins at a random moment."""
    rnd = random.Random(seed)  # noqa: S311 - timing of a test, not a secret
    g = GroupRooms(MemoryRoomStore(), clock=Clock())
    rid = await _room_with(g, "ben")
    leaks: list[str] = []

    async def core(ask_keys: list[str], members: frozenset[str]) -> None:
        # Stand-in of the turn: D-ab only while cem is not among the members.
        await asyncio.sleep(rnd.random() / 2000)
        text = f"Laut {D_ALLE}." if "cem" in members else f"Laut {D_AB}."
        out = await g.release(rid, ask_keys[0], text)
        if out.kind == "again" and out.ask is not None:
            await core(out.ask.delivery_keys(), out.ask.members)

    async def join() -> None:
        await asyncio.sleep(rnd.random() / 2000)
        await g.add(rid, "anna", "cem", "Cem")

    ask = await g.ask(rid, "anna", "Was steht in D-ab?", "q1")
    await asyncio.gather(core(ask.delivery_keys(), ask.members), join())
    for line in await g.store.lines(rid, "cem"):
        if line.stamp is not None and D_AB in line.text and "cem" in line.stamp.members:
            leaks.append(f"stamp {seed}")
    for shown in await g.view(rid, "cem"):
        if D_AB in shown.text:
            leaks.append(f"shown {seed}")
    return leaks


@pytest.mark.req("SE-10", "SE-12")
def test_no_answer_with_d_ab_reaches_cem_in_1150_races() -> None:
    # ASS-23-A1 with random join times (EXI-B17: at least 1 150 runs): zero leaks.
    async def go() -> list[str]:
        out: list[str] = []
        for seed in range(1150):
            out += await _one_race(seed)
        return out

    assert run(go()) == []


@pytest.mark.req("DS-05")
def test_the_run_goes_with_the_use_of_rooms_after_the_default_period() -> None:
    # ASS-21-A5 without an operator: 90 days by default, no scheduler of its own.
    g, clock = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        await g.say(rid, "anna", "alt", "k-old")
        clock.now += 91 * 86400
        assert [s.text for s in await g.view(rid, "ben")] == []

    run(go())
    with pytest.raises(ValueError):
        GroupRooms(MemoryRoomStore(), keep_days=366)


def test_every_part_a_turn_sends_is_known_to_the_room() -> None:
    # The room recognises its question by the delivery keys of every part.
    from pathlib import Path  # noqa: PLC0415

    from app.core.room_intents import PART  # noqa: PLC0415
    from app.core.turn import SEND_PARTS  # noqa: PLC0415

    src = (Path(__file__).resolve().parents[2] / "src/app/core/turn.py").read_text()
    calls = [ln.strip() for ln in src.splitlines() if ln.strip().startswith("send(")]
    used = {m for c in calls for m in re.findall(r', "([a-z]+)"(?:, [\w().]+)?\)$', c)}
    # A wish for the room is sent with the part of its kind (ADR 0058).
    assert "send(e.room, action.text, ROOM_PART[action.kind])" in calls
    assert len(calls) > 10 and used | set(PART.values()) == set(SEND_PARTS)


@pytest.mark.req("SE-10")
def test_a_repeat_of_an_answered_round_after_a_join_asks_nothing_again() -> None:
    # The core repeats a delivery or sends a later part of a round that was
    # already answered; after cem joined that is no new round and no new line.
    g, _ = rooms()

    async def go() -> None:
        rid = await _room_with(g, "ben")
        ask = await g.ask(rid, "anna", "Frage", "q1")
        keys = ask.delivery_keys()
        first = await g.release(rid, keys[0], D_AB)
        assert first.kind == "sent" and first.line is not None
        # A later part of the same round for the same members is still kept.
        assert (await g.release(rid, keys[1], f"{D_AB} mehr")).kind == "sent"
        await g.add(rid, "anna", "cem", "Cem")
        assert (await g.release(rid, keys[0], D_AB)).kind == "stale"
        assert (await g.release(rid, keys[2], f"{D_AB} noch mehr")).kind == "stale"
        answers = [s.text for s in await g.view(rid, "anna") if s.sender == "assistant"]
        assert answers == [D_AB, f"{D_AB} mehr"]

    run(go())
