"""The note on withheld content, for the asker only (F-ASS-20, ASS-24; ADR 0057).

When the gate kept back hits of a group room's read that not every member may
see, the turn sends one more part to the room: the fixed note under the
answer. Only a web group room `room:<id>` gets it, because only assist-api's
room channel keeps it for the asker alone. A chat-bridge group room (Matrix
`!group:...`) posts every part into the shared room, so it gets nothing: its
outgoing parts are the same with and without withheld hits. The answer itself
is the same in both cases, and the note says nothing of what or how much was
kept back.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from app.core.group_rooms import channel_room
from app.core.platform_tools import PlatformTool
from app.core.turn import WITHHELD_NOTE, WITHHELD_PART, send_key
from app.i18n.catalog import translate

from .test_platform_tools_turn import SEARCH, ask, with_tools
from .test_room_answers_turn import RoomServer, in_group, turn
from .test_turn import DM, GROUP, event, texts

WEB = channel_room("0123456789abcdef0123456789abcdef")


class Withholding(RoomServer):
    """A room read after the rights intersection: `withheld` says hits were kept back."""

    def __init__(self, *, withheld: bool, safe: bool = True) -> None:
        super().__init__(safe=safe)
        self.withheld = withheld

    async def __call__(self, tool: PlatformTool, args: dict[str, Any]) -> dict[str, Any]:
        out = await super().__call__(tool, args)
        return {**out, "withheld": self.withheld, "procedure": "check_access"}


def _keys(r: Any) -> list[str]:
    return [o.key for o in r.outgoing]


def in_web_room(instance: str = "web") -> Any:
    return replace(event("Vera, wie viel Toner ist da?", room=WEB), instance=instance)


def web_tools() -> Any:
    c = with_tools(SEARCH)
    return replace(c, profiles={**c.profiles, WEB: c.profiles[GROUP]})


@pytest.mark.req("SE-10", "SE-12")
def test_withheld_hits_add_the_fixed_note_as_its_own_part_in_a_web_room() -> None:
    e, c = in_web_room(), web_tools()
    r, journal = turn(e, c, ask(), Withholding(withheld=True), SEARCH)
    answer, note = texts(r, WEB)
    assert "30 Tage" in answer and note == translate(WITHHELD_NOTE, c.lang)
    key = send_key(e.instance, e.room, e.message_id, e.room, WITHHELD_PART)
    assert _keys(r)[-1] == key
    assert texts(r, DM) == []
    assert ("turn.room_withheld", {}) in journal


@pytest.mark.req("SE-10", "SE-12")
def test_the_answer_in_a_web_room_is_the_same_with_and_without_withheld_hits() -> None:
    # ASS-24-A2 on the core's side: same question, same script model, same answer.
    e = in_web_room()
    with_, _ = turn(e, web_tools(), ask(), Withholding(withheld=True), SEARCH)
    without, _ = turn(e, web_tools(), ask(), Withholding(withheld=False), SEARCH)
    assert with_.outgoing[0] == without.outgoing[0]
    assert len(without.outgoing) == 1 and len(with_.outgoing) == 2


@pytest.mark.req("SE-10", "SE-12")
def test_a_chat_bridge_group_room_gets_no_note_and_the_same_parts() -> None:
    # ASS-24-A1/A2/A4: the bridge posts every part into the shared room, so the
    # other members would learn that something was kept back. Nothing is sent.
    e = in_group()
    with_, journal = turn(e, with_tools(SEARCH), ask(), Withholding(withheld=True), SEARCH)
    without, _ = turn(e, with_tools(SEARCH), ask(), Withholding(withheld=False), SEARCH)
    note = translate(WITHHELD_NOTE, "de")
    assert all(note not in t for t in texts(with_, GROUP) + texts(with_, DM))
    assert with_.outgoing == without.outgoing
    assert ("turn.room_withheld", {}) not in journal


@pytest.mark.req("SE-10")
def test_no_note_when_the_answer_goes_to_the_direct_room() -> None:
    # Not evaluated for the room: the asker gets the whole answer alone, no note.
    r, _ = turn(
        in_group(), with_tools(SEARCH), ask(), Withholding(withheld=True, safe=False), SEARCH
    )
    note = translate(WITHHELD_NOTE, "de")
    assert all(note not in t for t in texts(r, GROUP) + texts(r, DM))


@pytest.mark.req("SE-12")
def test_a_web_room_id_from_another_channel_gets_no_note() -> None:
    # Only assist-api's own channel keeps the part for the asker alone.
    e = in_web_room(instance="matrix")
    with_, journal = turn(e, web_tools(), ask(), Withholding(withheld=True), SEARCH)
    without, _ = turn(e, web_tools(), ask(), Withholding(withheld=False), SEARCH)
    assert with_.outgoing == without.outgoing and len(with_.outgoing) == 1
    assert ("turn.room_withheld", {}) not in journal
