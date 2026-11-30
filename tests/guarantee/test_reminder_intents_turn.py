"""Reminders of the person from the conversation, with a scripted model (ASS-13-A1, ASS-18-A5).

The turn runs with the real gate, audience rule and output check; the model
is a script. A wish about the person's reminders stores and reads nothing in
the core: it leaves the turn as one send to the person's direct room that
carries the action, with the expression of time as said, never a moment.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.channels.contract import ChannelEvent
from app.core.reminder_intents import (
    CREATE_TOOL,
    LIST_TOOL,
    MOVE_TOOL,
    TOOLS,
    ReminderActs,
    parse_action,
)
from app.core.turn import PlannerStep, Proposal, TurnPorts, handle_message, send_key
from app.core.turn_gate import LocalGate

from .test_turn import ANNA, DM, GROUP, Planner, Reader, Workspace, ctx


class Seeing(Planner):
    """Records the names of the tools offered in each step."""

    def __init__(self, *steps: PlannerStep) -> None:
        super().__init__(*steps)
        self.offered: list[list[str]] = []

    async def plan(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
        self.offered.append([t["function"]["name"] for t in tools])
        return await super().plan(messages, tools)


def said(text: str, *, room: str = DM, mid: str = "m1") -> ChannelEvent:
    return ChannelEvent(
        instance="web",
        room=room,
        sender_id=ANNA,
        display_name=ANNA,
        kind="message",
        message_id=mid,
        text=text,
        direct=room == DM,
    )


def turn(e: ChannelEvent, planner: Planner, *, acts: bool = True, lang: str = "de") -> Any:
    c = ctx(lang=lang, disclosed=frozenset({DM, GROUP}))
    ports = TurnPorts(
        planner,
        Reader(),
        LocalGate(c, Workspace()),
        lambda k, f: None,
        reminder_acts=ReminderActs(lang) if acts else None,
    )
    return asyncio.run(handle_message(e, c, ports))


def actions(result: Any) -> list[tuple[str, str, dict[str, Any]]]:
    return [(o.room, o.key, dict(o.action)) for o in result.outgoing if o.action]


def told(planner: Planner) -> list[str]:
    return [m["content"] for m in planner.seen[-1] if m["role"] == "tool"]


@pytest.mark.req("FA-61", "FA-24")
def test_ass_13_a1_the_wish_leaves_the_turn_with_the_expression_of_time_only() -> None:
    planner = Seeing(
        PlannerStep(
            text=None,
            calls=(
                Proposal(
                    CREATE_TOOL,
                    {"text": "Blumen gießen", "zeitausdruck": "morgen um neun"},
                ),
            ),
        ),
        PlannerStep(text="Ich zeige Ihnen die Karte.", calls=()),
    )
    r = turn(said("Erinnere mich morgen um neun ans Blumengießen"), planner)
    assert set(TOOLS) <= set(planner.offered[0])
    assert [o.text for o in r.outgoing if not o.action] == ["Ich zeige Ihnen die Karte."]
    [(room, key, action)] = actions(r)
    assert room == DM
    assert key == send_key("web", DM, "m1", DM, "reminder-0")
    assert action == {
        "kind": "reminder_create",
        "lang": "de",
        "text": "Blumen gießen",
        "when": "morgen um neun",
    }
    assert parse_action(action).when == "morgen um neun"
    # The planner hears that a card waits; nothing is stored in the core.
    assert "ASSIST-REMINDER-INTENT-CARD" in told(planner)[0]


@pytest.mark.req("FA-61")
def test_ass_18_a5_show_and_move_leave_the_turn_as_actions() -> None:
    show = Planner(
        PlannerStep(text=None, calls=(Proposal(LIST_TOOL, {}),)),
        PlannerStep(text="Hier sind Ihre Erinnerungen.", calls=()),
    )
    [(_, _, listed)] = actions(turn(said("Welche Erinnerungen habe ich?"), show))
    assert listed == {"kind": "reminder_list", "lang": "de"}
    move = Planner(
        PlannerStep(
            text=None,
            calls=(Proposal(MOVE_TOOL, {"ziel": "Rechnung", "zeitausdruck": "übermorgen um 10"}),),
        ),
        PlannerStep(text="Bitte bestätigen Sie.", calls=()),
    )
    [(_, _, moved)] = actions(
        turn(said("Schieb die Rechnung auf übermorgen um 10", mid="m2"), move)
    )
    assert moved == {
        "kind": "reminder_move",
        "lang": "de",
        "target": "Rechnung",
        "when": "übermorgen um 10",
    }


@pytest.mark.req("FA-61")
def test_the_language_of_the_person_goes_along() -> None:
    planner = Planner(
        PlannerStep(text=None, calls=(Proposal(LIST_TOOL, {}),)),
        PlannerStep(text="Here they are.", calls=()),
    )
    [(_, _, action)] = actions(turn(said("Show my reminders"), planner, lang="en"))
    assert action["lang"] == "en"


@pytest.mark.req("FA-61", "AR-06")
def test_one_wish_per_message_and_exact_arguments() -> None:
    planner = Planner(
        PlannerStep(
            text=None,
            calls=(
                Proposal(CREATE_TOOL, {"text": "Eins", "zeitausdruck": "morgen", "at": "x"}),
                Proposal(CREATE_TOOL, {"text": "Zwei", "zeitausdruck": "morgen"}),
                Proposal(LIST_TOOL, {}),
            ),
        ),
        PlannerStep(text="So.", calls=()),
    )
    r = turn(said("Erinnere mich"), planner)
    assert [a["text"] for _, _, a in actions(r)] == ["Zwei"]
    replies = told(planner)
    assert "ASSIST-REMINDER-INTENT-INVALID" in replies[0]
    assert "ASSIST-REMINDER-INTENT-ONE" in replies[2]


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    "args",
    [
        {"text": "x" * 501, "zeitausdruck": "morgen"},
        {"text": "Rechnung", "zeitausdruck": "y" * 201},
        {"text": "Rech" + chr(0x202E) + "nung", "zeitausdruck": "morgen"},
        {"text": 3, "zeitausdruck": "morgen"},
        ["Rechnung", "morgen"],
    ],
)
def test_bounded_text_and_time_without_control_characters(args: Any) -> None:
    planner = Planner(
        PlannerStep(text=None, calls=(Proposal(CREATE_TOOL, args),)),
        PlannerStep(text="So.", calls=()),
    )
    r = turn(said("Erinnere mich"), planner)
    assert actions(r) == []
    assert "ASSIST-REMINDER-INTENT-INVALID" in told(planner)[0]


@pytest.mark.req("FA-61", "AR-04")
def test_no_reminder_text_from_what_was_read_in_the_turn() -> None:
    planner = Planner(
        PlannerStep(text=None, calls=(Proposal("calendar_today", {}),)),
        PlannerStep(
            text=None,
            calls=(
                Proposal(
                    CREATE_TOOL,
                    {"text": "Teamrunde 10:00", "zeitausdruck": "morgen um 9"},
                ),
            ),
        ),
        PlannerStep(text="Nein.", calls=()),
    )
    r = turn(said("Was steht heute an? Und erinnere mich daran"), planner)
    assert actions(r) == []
    assert "ASSIST-MEMORY-FROM-CONTENT" in told(planner)[-1]


@pytest.mark.req("FA-61", "SE-10")
def test_no_reminder_wish_in_a_group_room_or_without_the_port() -> None:
    cases = ((said("Vera, erinnere mich", room=GROUP), True), (said("erinnere mich"), False))
    for e, acts in cases:
        planner = Seeing(
            PlannerStep(text=None, calls=(Proposal(LIST_TOOL, {}),)),
            PlannerStep(text="Nein.", calls=()),
        )
        r = turn(e, planner, acts=acts)
        assert not set(TOOLS) & {n for step in planner.offered for n in step}
        assert actions(r) == []


def test_parse_action_takes_exactly_the_fields_of_its_kind() -> None:
    ok = {"kind": "reminder_create", "lang": "de", "text": "x", "when": "morgen"}
    assert parse_action(ok).text == "x"
    assert parse_action({"kind": "reminder_list", "lang": "en"}).lang == "en"
    move = {"kind": "reminder_move", "lang": "de", "target": "x", "when": "morgen"}
    assert parse_action(move).target == "x"
    for bad in (
        {**ok, "target": "y"},
        {**ok, "lang": "fr"},
        {**ok, "kind": "memory"},
        {**ok, "text": ""},
        {**ok, "text": "x" * 501},
        {**ok, "when": "y" * 201},
        {"kind": "reminder_list", "lang": "de", "text": "x"},
        {**move, "target": "\x00"},
        ["reminder_list"],
    ):
        with pytest.raises(ValueError, match="action"):
            parse_action(bad)
