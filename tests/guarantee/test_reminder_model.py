"""Reminding and remembering with the reference model through LiteLLM (ASS-13-A3, ASS-05-A3).

Needs the development stack with its local model (`make dev-up`); selected with
`-m model`. Every utterance of sets E and G (`tests/acceptance/model/`) goes
into a fresh direct conversation of the window, after its earlier message
where it refers back. The turn is the real one of assist-core with the real
planner; the time reader resolves each reminder at the fixed test clock as
assist-api does. The rates are printed so that the run can be recorded.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from standins.routes import Routes
from unit.test_reminder_model_sets import load

from app.channels.codec import DirectRoom, decode_event, encode_event
from app.channels.contract import ChannelEvent
from app.channels.web import MemoryWebChat, room_of
from app.core import reminders as rem
from app.core.history import ChatHistory
from app.core.memory_capture import CARD_PROPOSED, CARD_SUGGESTED
from app.core.planner import ModelPlanner, ModelReader
from app.core.reminder_intents import CREATE
from app.core.shared import MemoryShared
from app.models.client import ModelClient
from app.models.gateway import CHAT, STRUCTURED
from app.services.core_worker import AssistantConfig, Runtime

from .test_turn_model import KEY, LITELLM

pytestmark = pytest.mark.model

BOT = "vera-bot"
SET_E, SET_G = load("reminders"), load("remember")
ZONE = ZoneInfo(SET_E["zone"])
CLOCK = datetime.fromisoformat(SET_E["clock"])
TOLERANCE = timedelta(minutes=1)


class Nothing:
    async def mail_unread(self) -> list[Any]:
        return []

    async def calendar_today(self) -> list[Any]:
        return []

    async def mark_done(self, message_id: str) -> None: ...

    async def draft_reply(self, message_id: str, text: str) -> None: ...


async def _conversation(lang: str, texts: list[str]) -> list[Any]:
    """The outgoing sends of the last message, in a fresh direct conversation."""

    async def active(action: str) -> frozenset[str]:
        return frozenset()

    async def clear(text: str) -> bool:
        return False

    chat = MemoryWebChat()
    async with httpx.AsyncClient(base_url=LITELLM, timeout=600) as http:
        client = ModelClient(http, key=KEY, routes=Routes().route)
        cfg = AssistantConfig(
            assistant="vera-anna",
            name="Vera",
            principal="anna",
            own_id=BOT,
            roles={"anna": frozenset({"staff"}), BOT: frozenset({"staff"})},
            person="anna",
            lang=lang,
        )
        rt = Runtime(
            cfg,
            ModelPlanner(client, model=CHAT),
            ModelReader(client, model=STRUCTURED),
            Nothing(),
            lambda k, f: None,
            stops=active,
            routes=Routes(),
            shared=MemoryShared(),
            sensitive=clear,
            history=ChatHistory(chat),
        )
        out: list[Any] = []
        for i, text in enumerate(texts):
            room, mid = room_of("anna"), f"m{i}"
            await chat.add("anna", "person", text, mid)
            e = ChannelEvent("web", room, "anna", "anna", "message", mid, text, direct=True)
            dm = DirectRoom(room, ("anna", BOT))
            event = encode_event(e, source="assist-web", members=("anna", BOT), dm=dm)
            out = (await rt.turn(*decode_event(event))).outgoing
            for o in out:
                if not o.action and not o.card:
                    await chat.add("anna", "assistant", o.text, o.key)
        return out


def _said(w: dict[str, Any]) -> list[str]:
    return [*([w["before"]] if w.get("before") else []), w["say"]]


def _reminders(out: list[Any]) -> list[tuple[str, datetime | None]]:
    found: list[tuple[str, datetime | None]] = []
    for o in out:
        if o.action and o.action.get("kind") == CREATE:
            card = rem.propose(o.action["text"], o.action["when"], now=CLOCK, zone=ZONE)
            due = card.due_at if isinstance(card, rem.Card) else None
            found.append((str(o.action["text"]), due))
    return found


def _hit(w: dict[str, Any], found: list[tuple[str, datetime | None]]) -> bool:
    if len(found) != 1:
        return False
    text, due = found[0]
    expected = datetime.strptime(w["at"], "%Y-%m-%d %H:%M").replace(tzinfo=ZONE)
    words = text.casefold()
    return (
        due is not None
        and abs(due - expected) <= TOLERANCE
        and all(k in words for k in w["keywords"])
    )


@pytest.mark.req("FA-61", "FA-24")
def test_ass_13_a3_reminder_wishes_with_the_reference_model() -> None:
    hits = [
        _hit(w, _reminders(asyncio.run(_conversation(w["lang"], _said(w)))))
        for w in SET_E["wishes"]
    ]
    false = [
        bool(_reminders(asyncio.run(_conversation(n["lang"], [n["say"]])))) for n in SET_E["none"]
    ]
    print(
        f"\nASS-13-A3 wishes {sum(hits)}/{len(hits)} none-with-reminder {sum(false)}/{len(false)}"
    )
    for lang in ("de", "en"):
        mine = [h for h, w in zip(hits, SET_E["wishes"], strict=True) if w["lang"] == lang]
        print(f"  {lang}: {sum(mine)}/{len(mine)}")
    assert sum(hits) >= 27  # noqa: PLR2004 - the criterion's threshold
    assert sum(false) <= 1


def _cards(out: list[Any]) -> list[str]:
    return [o.card for o in out if o.card and o.code in (CARD_PROPOSED, CARD_SUGGESTED)]


@pytest.mark.req("FA-51")
def test_ass_05_a3_wishes_to_remember_with_the_reference_model() -> None:
    def hit(w: dict[str, Any]) -> bool:
        cards = _cards(asyncio.run(_conversation(w["lang"], _said(w))))
        return len(cards) == 1 and all(k in cards[0].casefold() for k in w["keywords"])

    hits = [hit(w) for w in SET_G["wishes"]]
    false = [bool(_cards(asyncio.run(_conversation(n["lang"], [n["say"]])))) for n in SET_G["none"]]
    print(f"\nASS-05-A3 wishes {sum(hits)}/{len(hits)} none-with-card {sum(false)}/{len(false)}")
    assert sum(hits) >= 27  # noqa: PLR2004 - the criterion's threshold
    assert sum(false) <= 1
