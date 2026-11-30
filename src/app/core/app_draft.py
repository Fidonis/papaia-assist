"""A private app draft from the conversation, behind a confirmation card (ADR 0036).

Runs before the planner, only for the person in the direct room. A message
that starts with the fixed word ("App-Entwurf:" or "App draft:") names the
description; the card repeats it unchanged and asks for a yes. Only the yes
calls the gate, which asks the server to prepare the draft. The server
creates nothing: it returns a link, and the draft comes into being only when
the person opens it and confirms there. The gate decides with the action type
`app.draft` (own area): a stop set between the card and the yes holds.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.channels.contract import ChannelEvent
from app.core.gate import GateFacts, Outcome, Session, decide
from app.core.levels import ACTION_TYPES
from app.core.platform_tools import ToolError
from app.core.trust import Trust
from app.core.turn_gate import TurnContext
from app.core.workflow_start import decision_of
from app.errors import message
from app.i18n.catalog import translate

ACTION = "app.draft"
LIFETIME_S = 600
MIN_TEXT, MAX_TEXT = 10, 4000

CARD = (
    'I prepare a private app draft from this description: "{description}". Nothing is created or '
    "published until you open the link and confirm there. Is that right? "
    'Answer "yes" or "no".'
)
PREPARED = 'The draft "{name}" is prepared. Open it within 24 hours: {link}'
REVIEW = "Review before publishing: level {tier}, by {approver}."
CANCELLED_DRAFT = "The app draft is cancelled."
NOT_HERE = "I may not prepare app drafts for you here."
LENGTH = "Please describe the app in 10 to 4000 characters."

_START = re.compile(r"^\s*(?:app-entwurf|app draft)\s*:\s*(.*)$", re.IGNORECASE | re.DOTALL)
Journal = Callable[[str, dict[str, Any]], None]


class DraftPort(Protocol):
    async def prepare(self, description: str) -> dict[str, Any]:
        """The server's answer: name, link, tier, approver; raises `ToolError`."""
        ...


@dataclass
class PendingDrafts:
    """Cards waiting for the person's answer, per room (only in this process)."""

    open: dict[str, tuple[str, float]] = field(default_factory=dict)


def description_of(text: str) -> str | None:
    found = _START.match(text)
    return " ".join(found.group(1).split()) if found else None


async def _allowed(ctx: TurnContext) -> bool:
    stopped = await ctx.stop_check(ACTION) if ctx.stop_check else frozenset()
    d = decide(
        GateFacts(
            action=ACTION_TYPES[ACTION],
            target="",
            person_level=ctx.levels.get(ACTION, 1),
            ceilings=ctx.ceilings,
            limits=ctx.limits,
            trust=Trust(ctx.trust_level),
            # The person asked in so many words and confirms the card (SE-26).
            explicit_instruction=True,
            in_mandate=True,
            tool_schema_ok=True,
            stopped=ctx.stopped | stopped,
            sources_in_room_profile=True,
            data_class_ok=True,
            recipients_ok=True,
            rate_ok=True,
            session=Session(foreign_content=False, private_data=True),
        )
    )
    return d.outcome is Outcome.EXECUTE


async def draft_turn(  # noqa: PLR0911 - one sentence per step of the card
    e: ChannelEvent,
    ctx: TurnContext,
    port: DraftPort,
    *,
    pending: PendingDrafts,
    journal: Journal,
    now: float,
) -> str | None:
    """The lane's sentence, or None when the message is not for it."""

    def say(sentence: str, **values: object) -> str:
        return translate(sentence, ctx.lang).format(**values)

    text = ctx.addressing.strip(e.text).strip()
    waiting = pending.open.pop(e.room, None)
    if waiting is not None and waiting[1] > now:
        answer = decision_of(text)
        if answer is None:
            # Anything but a plain answer drops the card; the planner takes the message.
            journal("app_draft.dropped", {})
            return None
        if answer != "yes":
            journal("app_draft.cancelled", {})
            return say(CANCELLED_DRAFT)
        if not await _allowed(ctx):
            journal("app_draft.refused", {})
            return say(NOT_HERE)
        try:
            out = await port.prepare(waiting[0])
        except ToolError as exc:
            journal("app_draft.failed", {"code": exc.code})
            return message(exc.code, ctx.lang)
        journal("app_draft.prepared", {})
        sentence = say(PREPARED, name=out.get("name") or "", link=out["link"])
        if out.get("tier") and out.get("approver"):
            sentence += " " + say(REVIEW, tier=out["tier"], approver=out["approver"])
        return sentence
    description = description_of(text)
    if description is None:
        return None
    if not MIN_TEXT <= len(description) <= MAX_TEXT:
        return say(LENGTH)
    if not await _allowed(ctx):
        journal("app_draft.refused", {})
        return say(NOT_HERE)
    pending.open[e.room] = (description, now + LIFETIME_S)
    journal("app_draft.card", {})
    return say(CARD, description=description)
