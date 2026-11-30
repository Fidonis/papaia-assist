"""Answers a server evaluated for the whole group room, and app drafts behind a card (ADR 0036).

The turn runs with the real gate decision, audience rule, reader acceptance
and output check; the model, the tool server and the gate service are
stand-ins.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest

from app.core.app_draft import PendingDrafts
from app.core.audience import Member, Room, room_profile
from app.core.content import DataClass
from app.core.platform_tools import PlatformTool, ToolError
from app.core.turn import PlannerStep, Proposal, TurnPorts, handle_message
from app.core.turn_gate import LocalGate, Platform, TurnContext

from .test_platform_tools_turn import SEARCH, STOCK, Reader, ask, with_tools
from .test_turn import ANNA, BEN, BOT, DM, GROUP, ROLES, Planner, Workspace, event, mail, texts

LINK = "https://apps.test/a/lager"


class RoomServer:
    """What the gate service answers for a server that evaluated the room."""

    def __init__(self, *, safe: bool = True, abstracted: bool = False, cls: str = "internal"):
        self.safe, self.abstracted, self.cls = safe, abstracted, cls
        self.calls: list[str] = []

    async def __call__(self, tool: PlatformTool, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(tool.name)
        text = "Anzahl: 3" if self.abstracted else "Toner: 4 Stück"
        return {
            "text": text,
            "truncated": False,
            "data_class": self.cls,
            "room_safe": self.safe,
            "abstracted": self.abstracted,
            "link": LINK if self.abstracted else "",
        }


def turn(
    e: Any,
    c: TurnContext,
    planner: Planner,
    server: Any,
    *tools: PlatformTool,
    ws: Workspace | None = None,
) -> tuple[Any, list[tuple[str, dict[str, Any]]]]:
    journal: list[tuple[str, dict[str, Any]]] = []
    gate = LocalGate(c, ws or Workspace(), platform=Platform(tools, server))
    ports = TurnPorts(planner, Reader(), gate, lambda k, f: journal.append((k, f)))
    return asyncio.run(handle_message(e, c, ports)), journal


def in_group(text: str = "Vera, wie viel Toner ist da?") -> Any:
    return event(text, room=GROUP)


@pytest.mark.req("SE-10", "SE-12")
@pytest.mark.sector("G-02")
def test_an_answer_the_server_evaluated_for_all_members_stays_in_the_group_room() -> None:
    server = RoomServer()
    r, journal = turn(in_group(), with_tools(SEARCH), ask(), server, SEARCH)
    assert server.calls == ["wiki__search_pages"]
    [answer] = texts(r, GROUP)
    assert "30 Tage" in answer and texts(r, DM) == []
    assert ("turn.room_answer", {"links": 0}) in journal


@pytest.mark.req("SE-10", "SE-12")
def test_an_abstracted_answer_carries_the_apps_link_and_names_no_member() -> None:
    r, _ = turn(in_group(), with_tools(SEARCH), ask(), RoomServer(abstracted=True), SEARCH)
    [answer] = texts(r, GROUP)
    assert LINK in answer and "Nicht alle in diesem Raum" in answer
    assert BEN not in answer and "@ben" not in answer.lower()


@pytest.mark.req("SE-10")
def test_an_answer_the_server_did_not_evaluate_for_the_room_goes_to_the_direct_room() -> None:
    r, _ = turn(in_group(), with_tools(SEARCH), ask(), RoomServer(safe=False), SEARCH)
    assert len(texts(r, GROUP)) == 1 and "30 Tage" not in texts(r, GROUP)[0]
    assert len(texts(r, DM)) == 1


@pytest.mark.req("SE-10", "SE-11")
def test_a_mail_read_in_the_same_turn_sends_the_answer_to_the_direct_room() -> None:
    planner = Planner(
        PlannerStep(text=None, calls=(Proposal("wiki__search_pages", {"query": "x"}),)),
        PlannerStep(text=None, calls=(Proposal("mail_unread", {}),)),
        PlannerStep(text="Sie haben 30 Tage Urlaub im Jahr.", calls=()),
    )
    ws = Workspace([mail("a1", "Hallo")])
    r, _ = turn(in_group(), with_tools(SEARCH), planner, RoomServer(), SEARCH, ws=ws)
    assert "30 Tage" not in texts(r, GROUP)[0] and len(texts(r, DM)) == 1


@pytest.mark.req("SE-10", "SE-14")
def test_content_above_the_rooms_own_ceiling_goes_to_the_direct_room() -> None:
    c = with_tools(STOCK)
    members = (
        Member(ANNA, ROLES, linked=True),
        Member(BOT, ROLES, linked=True),
        Member(BEN, ROLES, linked=True),
    )
    low = room_profile(Room(GROUP, members, DataClass.INTERNAL, 0, False), ROLES)
    c = replace(c, profiles={**c.profiles, GROUP: low})
    server = RoomServer(cls="confidential")
    r, _ = turn(in_group(), c, ask("erp__stock"), server, STOCK)
    assert "30 Tage" not in texts(r, GROUP)[0] and len(texts(r, DM)) == 1


# -- app drafts behind the confirmation card -----------------------------------------


class Drafts:
    def __init__(self, error: str = "") -> None:
        self.asked: list[str] = []
        self.error = error

    async def prepare(self, description: str) -> dict[str, Any]:
        self.asked.append(description)
        if self.error:
            raise ToolError(self.error)
        return {
            "name": "Urlaubsliste",
            "link": "https://apps.test/my-apps/new#assistant-draft=x",
            "tier": "T",
            "approver": "Team",
        }


def draft_turns(
    *messages: str, c: TurnContext | None = None, drafts: Drafts | None = None, room: str = DM
) -> tuple[list[list[str]], Drafts, Planner]:
    drafts = drafts or Drafts()
    pending = PendingDrafts()
    planner = Planner()
    c = c or with_tools(SEARCH, trust_level=3)
    out = []
    for i, text in enumerate(messages):
        ports = TurnPorts(
            planner,
            Reader(),
            LocalGate(c, Workspace()),
            lambda k, f: None,
            drafts=drafts,
            pending_drafts=pending,
            clock=lambda: 1_800_000_000.0,
        )
        r = asyncio.run(handle_message(event(text, room=room, mid=f"m{i}"), c, ports))
        out.append(texts(r, room))
    return out, drafts, planner


@pytest.mark.req("SE-26", "AR-09")
def test_a_draft_is_prepared_only_after_the_persons_yes_on_the_card() -> None:
    said, drafts, _ = draft_turns("App-Entwurf: Eine Liste für Urlaubsanträge im Team", "ja")
    assert "Eine Liste für Urlaubsanträge im Team" in said[0][-1] and "ja" in said[0][-1]
    assert drafts.asked == ["Eine Liste für Urlaubsanträge im Team"]
    assert "https://apps.test/my-apps/new#assistant-draft=x" in said[1][-1]
    assert "Stufe T" in said[1][-1]


@pytest.mark.req("SE-26")
def test_no_or_anything_else_prepares_nothing() -> None:
    said, drafts, _ = draft_turns("App-Entwurf: Eine Liste für Urlaubsanträge", "nein")
    assert drafts.asked == [] and "abgebrochen" in said[1][-1]
    _, drafts, planner = draft_turns("App-Entwurf: Eine Liste für Urlaubsanträge", "Wie spät?")
    # Another message drops the card; the planner answers it.
    assert drafts.asked == [] and len(planner.seen) == 1


@pytest.mark.req("SE-07", "FA-73")
def test_below_medium_trust_or_under_a_stop_no_card_is_shown() -> None:
    said, drafts, _ = draft_turns(
        "App-Entwurf: Eine Liste für Urlaubsanträge", c=with_tools(SEARCH, trust_level=0)
    )
    assert drafts.asked == [] and "darf ich keine App-Entwürfe" in said[0][-1]

    async def stops(action: str) -> frozenset[str]:
        return frozenset({"s"}) if action == "app.draft" else frozenset()

    said, drafts, _ = draft_turns(
        "App-Entwurf: Eine Liste für Urlaubsanträge",
        c=with_tools(SEARCH, trust_level=3, stop_check=stops),
    )
    assert drafts.asked == [] and "darf ich keine App-Entwürfe" in said[0][-1]


@pytest.mark.req("SE-10")
def test_drafts_are_never_offered_in_a_group_room() -> None:
    _, drafts, planner = draft_turns(
        "Vera, App-Entwurf: Eine Liste für Urlaubsanträge", "Vera, ja", room=GROUP
    )
    assert drafts.asked == [] and len(planner.seen) == 2


@pytest.mark.req("SE-26")
def test_a_refused_draft_is_said_with_its_message() -> None:
    said, _, _ = draft_turns(
        "App-Entwurf: Eine Liste für Urlaubsanträge",
        "ja",
        drafts=Drafts("ASSIST-DRAFT-QUALIFICATION"),
    )
    assert "Qualifikation" in said[1][-1]
