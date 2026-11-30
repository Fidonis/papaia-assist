"""Wishes for a group room of the window from the conversation (ASS-26-A1, ASS-27-A1; ADR 0058).

The turn runs with the real gate decision, audience rule and output check;
the model is a script. A wish for the room stores nothing in the core: it
leaves the turn as one send to the room that carries the action, with the
sources read in this turn as references.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest

from app.channels.addressing import Addressing
from app.channels.contract import ChannelEvent
from app.core.audience import Member, Room, room_profile
from app.core.content import DataClass
from app.core.room_intents import MEMORY_TOOL, REMINDER_TOOL, RoomActs, parse_action
from app.core.turn import PlannerStep, Proposal, TurnPorts, handle_message, send_key
from app.core.turn_gate import LocalGate, TurnContext

from .test_turn import ANNA, BEN, BOT, DM, ROLES, Planner, Reader, Workspace

WEB_ROOM = "room:" + "a" * 32


def web_ctx() -> TurnContext:
    members = (Member(ANNA, ROLES, linked=True), Member(BOT, ROLES, linked=True))
    dm = room_profile(Room(DM, members, DataClass.CONFIDENTIAL, 0, False), ROLES)
    room_members = (*members, Member(BEN, ROLES, linked=True))
    room = room_profile(Room(WEB_ROOM, room_members, DataClass.CONFIDENTIAL, 0, False), ROLES)
    return TurnContext(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        lang="de",
        addressing=Addressing(BOT, ("Vera",)),
        profiles={DM: dm, WEB_ROOM: room},
        dm_room=DM,
    )


def in_room(text: str, *, room: str = WEB_ROOM) -> ChannelEvent:
    return ChannelEvent(
        instance="web",
        room=room,
        sender_id=ANNA,
        display_name=ANNA,
        kind="message",
        message_id="ask1-0",
        text=text,
        direct=room == DM,
    )


def turn(e: ChannelEvent, planner: Planner, *, acts: bool = True) -> tuple[Any, Planner]:
    c = web_ctx()
    gate = LocalGate(c, Workspace())
    ports = TurnPorts(
        planner,
        Reader(),
        gate,
        lambda k, f: None,
        room_acts=RoomActs(lambda: gate.sources) if acts else None,
    )
    return asyncio.run(handle_message(e, c, ports)), planner


def actions(result: Any) -> list[tuple[str, str, dict[str, Any]]]:
    return [(o.room, o.key, dict(o.action)) for o in result.outgoing if o.action]


class Seeing(Planner):
    """Records the names of the tools offered in each step."""

    def __init__(self, *steps: PlannerStep) -> None:
        super().__init__(*steps)
        self.offered: list[list[str]] = []

    async def plan(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
        self.offered.append([t["function"]["name"] for t in tools])
        return await super().plan(messages, tools)


def key(part: str, room: str = WEB_ROOM) -> str:
    return send_key("web", room, "ask1-0", room, part)


@pytest.mark.req("FA-52", "FA-54")
def test_keeping_for_the_room_leaves_the_turn_as_one_action_to_the_room() -> None:
    planner = Seeing(
        PlannerStep(text=None, calls=(Proposal(MEMORY_TOOL, {"text": "Abnahme am Freitag"}),)),
        PlannerStep(text="Ist für den Raum festgehalten.", calls=()),
    )
    r, _ = turn(in_room("Vera, halte für den Raum fest: Abnahme am Freitag"), planner)
    assert MEMORY_TOOL in planner.offered[0] and REMINDER_TOOL in planner.offered[0]
    assert actions(r) == [
        (WEB_ROOM, key("room_memory"), {"kind": "memory", "text": "Abnahme am Freitag", "refs": []})
    ]
    # The action is what assist-api reads; it parses as such.
    assert parse_action(actions(r)[0][2]).text == "Abnahme am Freitag"


@pytest.mark.req("FA-61")
def test_a_room_reminder_carries_the_expression_of_time_not_a_moment_of_the_model() -> None:
    planner = Planner(
        PlannerStep(
            text=None,
            calls=(
                Proposal(
                    REMINDER_TOOL, {"text": "Abnahme vorbereiten", "zeitausdruck": "morgen um 10"}
                ),
            ),
        ),
        PlannerStep(text="Erledigt.", calls=()),
    )
    r, _ = turn(in_room("Vera, Raum-Erinnerung morgen um 10: Abnahme vorbereiten"), planner)
    [(room, k, action)] = actions(r)
    assert (room, k) == (WEB_ROOM, key("room_reminder"))
    assert action == {
        "kind": "reminder",
        "text": "Abnahme vorbereiten",
        "when": "morgen um 10",
        "refs": [],
    }


@pytest.mark.req("FA-54", "SE-11")
def test_sources_read_in_the_turn_go_along_as_references_only() -> None:
    planner = Planner(
        PlannerStep(text=None, calls=(Proposal("calendar_today", {}),)),
        PlannerStep(text=None, calls=(Proposal(MEMORY_TOOL, {"text": "Runde ist um zehn"}),)),
        PlannerStep(text="Notiert.", calls=()),
    )
    r, _ = turn(in_room("Vera, halte die Runde für den Raum fest"), planner)
    [(_, _, action)] = actions(r)
    assert action["refs"] == [
        {"catalog_id": "calendar", "resource_type": "event", "resource_id": "cal-1"}
    ]
    # Ids only: no title of the source in the action.
    assert "Teamrunde" not in str(action)


@pytest.mark.req("FA-54")
def test_one_wish_of_each_kind_per_message_and_exact_arguments() -> None:
    planner = Planner(
        PlannerStep(
            text=None,
            calls=(
                Proposal(MEMORY_TOOL, {"text": "Eins"}),
                Proposal(MEMORY_TOOL, {"text": "Zwei"}),
                Proposal(REMINDER_TOOL, {"text": "Drei", "zeitausdruck": "x", "extra": "1"}),
            ),
        ),
        PlannerStep(text="So.", calls=()),
    )
    r, planner = turn(in_room("Vera, halte fest"), planner)
    assert [a["text"] for _, _, a in actions(r)] == ["Eins"]
    told = [m["content"] for m in planner.seen[1] if m["role"] == "tool"]
    assert "ASSIST-ROOM-INTENT-ONE" in told[1]
    assert "ASSIST-ROOM-INTENT-INVALID" in told[2]


@pytest.mark.req("FA-54", "SE-10")
def test_no_room_wish_in_a_direct_conversation_or_without_the_port() -> None:
    for e, acts in ((in_room("halte fest", room=DM), True), (in_room("Vera, halte fest"), False)):
        planner = Seeing(
            PlannerStep(text=None, calls=(Proposal(MEMORY_TOOL, {"text": "Geheim"}),)),
            PlannerStep(text="Nein.", calls=()),
        )
        r, _ = turn(e, planner, acts=acts)
        assert MEMORY_TOOL not in planner.offered[0]
        assert actions(r) == []


def test_parse_action_takes_exactly_the_fields_of_its_kind() -> None:
    ok = {"kind": "memory", "text": "x", "refs": []}
    assert parse_action(ok).kind == "memory"
    for bad in (
        {**ok, "when": "morgen"},
        {**ok, "kind": "other"},
        {**ok, "text": ""},
        {**ok, "text": "x" * 2001},
        {"kind": "reminder", "text": "x", "refs": []},
        {"kind": "reminder", "text": "x", "when": "y" * 201, "refs": []},
        {**ok, "refs": [{"catalog_id": "A b", "resource_type": "d", "resource_id": "1"}]},
        {**ok, "refs": "none"},
        ["memory"],
    ):
        with pytest.raises(ValueError, match="action|refs"):
            parse_action(bad)
    reminder = parse_action({"kind": "reminder", "text": "x", "when": "morgen", "refs": []})
    assert replace(reminder, text="y").when == "morgen"
