"""The conversation around a workflow start: ask, show the card, start (ADR 0029, 0030).

Runs before the planner, only for the person in the direct room. Every
sentence is a fixed text of the catalogue; what the person typed is put into
it unchanged. The reader may point at values in the person's own message;
only what stands there as written and fits the field is kept, and the card
shows all of it before anything starts. The gate decides with the action
type `workflow.start`: below level 3 the workflow is only named, and a stop
set between the card and the confirmation holds (FA-73).
"""

from __future__ import annotations

import hmac
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any, Protocol

from app.channels.contract import ChannelEvent
from app.core.gate import APPROVAL_LEVEL, Decision, GateFacts, Outcome, Session, decide
from app.core.levels import ACTION_TYPES
from app.core.reader import ReaderRejectedError, accept
from app.core.trust import Trust
from app.core.turn_gate import SourceUnavailableError, TurnContext
from app.core.workflow_start import (
    ACTION,
    CHOICE,
    CONFIRM,
    FILL_TASK,
    LIFETIME_S,
    MANY,
    Draft,
    Field,
    Offer,
    WorkflowError,
    WorkflowPort,
    bound,
    change_of,
    decision_of,
    fill_request,
    grounded,
    key_of,
    match,
    missing,
    parse_value,
    rest_of,
    with_card,
)
from app.i18n.catalog import translate
from app.models.client import ModelError

Journal = Callable[[str, dict[str, Any]], None]
# The lane's sentence (or None) and whether the message is answered by it.
LaneAnswer = tuple[str | None, bool]

ASK = 'For "{title}" I still need: {fields}.'
ASK_OPTIONS = "Options: {options}."
ASK_NUMBER = "Please give a number that fits."
ASK_BOOLEAN = "Please answer yes or no."
ASK_SHORTER = "Please give at most {limit} characters."
STOP_HINT = 'To drop this, write "cancel".'
CHOOSE = "Which workflow do you mean? {choices}. Answer with the number."
CARD = 'I start "{title}" with: {values}.'
CARD_EMPTY = 'I start "{title}".'
CARD_HOW = 'It runs under your name. Is that right? Answer "yes" or "no".'
CARD_CHANGE = 'To change a value, write for example "{label}: ...".'
STARTED = '"{title}" is started. Run: {run}.'
CANCELLED = "The start is cancelled."
EXPIRED = "The request ran out. Please ask again."
ONLY_NAMED = (
    'For this there is the workflow "{title}". I may not start it; you can start it in Flow.'
)
NOT_STARTED = 'I could not start the workflow "{title}" ({code}).'
CHANGED = "The workflow changed in the meantime. Please ask again."
WAITS_VALUES = '"{title}" keeps waiting for: {fields}.'
WAITS_YES = '"{title}" keeps waiting for your yes.'

_CONTENT = re.compile(r"\w{2,}", re.UNICODE)


class Reader(Protocol):
    async def read_text(self, task: str, text: str) -> object: ...


async def _decide(ctx: TurnContext, target: str) -> Decision:
    stopped = await ctx.stop_check(ACTION) if ctx.stop_check else frozenset()
    return decide(
        GateFacts(
            action=ACTION_TYPES[ACTION],
            target=target,
            # Unset means what the organisation allows, as on the settings page.
            person_level=ctx.levels.get(ACTION, APPROVAL_LEVEL),
            ceilings=ctx.ceilings,
            limits=ctx.limits,
            trust=Trust(ctx.trust_level),
            explicit_instruction=False,
            in_mandate=True,
            tool_schema_ok=True,  # the pin of the offer is compared at the start
            stopped=ctx.stopped | stopped,
            sources_in_room_profile=True,
            data_class_ok=True,
            recipients_ok=True,
            rate_ok=True,
            session=Session(foreign_content=False, private_data=True),
        )
    )


class _Lane:
    def __init__(  # noqa: PLR0913 - the turn's event, context and ports
        self,
        e: ChannelEvent,
        ctx: TurnContext,
        port: WorkflowPort,
        journal: Journal,
        now: float,
        *,
        reader: Reader | None,
    ) -> None:
        self.e, self.ctx, self.port, self.journal, self.now = e, ctx, port, journal, now
        self.reader = reader
        self.text = ctx.addressing.strip(e.text).strip()

    def say(self, text: str, **values: object) -> str:
        return translate(text, self.ctx.lang).format(**values)

    async def drop(self, kind: str = "", **facts: object) -> None:
        await self.port.keep(self.e.room, None)
        if kind:
            self.journal(kind, facts)

    async def offers(self) -> list[Offer] | None:
        try:
            return await self.port.offered()
        except SourceUnavailableError as exc:
            self.journal("workflow.unavailable", {"code": exc.code})
            return None

    async def offer(self, draft: Draft) -> Offer | None:
        """The draft's workflow as offered now; None if it changed or is gone."""
        found = [o for o in await self.offers() or [] if o.workflow == draft.workflow]
        return found[0] if found and found[0].pin == draft.pin else None

    async def read(self, offer: Offer, draft: Draft, text: str) -> Draft:
        """The draft with the values the person's message gives for open fields."""
        open_fields = tuple(f for f in offer.fields if f.name not in draft.values)
        if self.reader is None or draft.plain or not open_fields or not _CONTENT.search(text):
            return draft
        try:
            raw = await self.reader.read_text(FILL_TASK, fill_request(open_fields, text))
            found = grounded(open_fields, text, accept(FILL_TASK, raw).fields.get("values"))
        except (ModelError, ReaderRejectedError):
            self.journal("workflow.reader_unavailable", {})
            return replace(draft, plain=True)
        self.journal("workflow.read", {"fields": sorted(found)})
        return replace(draft, values={**draft.values, **found})

    def ask(self, offer: Offer, fields: tuple[Field, ...], *, again: bool, hint: bool) -> str:
        parts = [self.say(ASK, title=offer.title, fields=", ".join(f.label for f in fields))]
        f = fields[0]
        if len(fields) > 1:
            pass
        elif f.options:
            parts.append(self.say(ASK_OPTIONS, options=", ".join(f.options)))
        elif f.kind == "boolean":
            parts.append(self.say(ASK_BOOLEAN))
        elif f.kind != "string" and again:
            parts.append(self.say(ASK_NUMBER))
        elif again:
            parts.append(self.say(ASK_SHORTER, limit=f.max_length))
        if hint:
            parts.append(self.say(STOP_HINT))
        return " ".join(parts)

    def card(self, offer: Offer, draft: Draft) -> str:
        labels = {f.name: f.label for f in offer.fields}
        shown = "; ".join(
            f"{labels[k]}: {_shown(v, self.ctx.lang)}" for k, v in draft.values.items()
        )
        parts = [
            self.say(CARD, title=offer.title, values=shown)
            if shown
            else self.say(CARD_EMPTY, title=offer.title),
            self.say(CARD_HOW),
        ]
        if draft.values:
            first = next(f.label for f in offer.fields if f.name in draft.values)
            parts.append(self.say(CARD_CHANGE, label=first))
        return " ".join(parts)

    async def advance(
        self, offer: Offer, draft: Draft, *, alone: bool = False, hint: bool = False
    ) -> str:
        open_fields = missing(offer, draft)
        if open_fields:
            # Without the reader a sentence cannot be taken apart: one field at a time.
            together = len(open_fields) > 1 and self.reader is not None and not draft.plain
            asked = open_fields if together and not alone else open_fields[:1]
            awaiting = MANY if len(asked) > 1 else asked[0].name
            await self.port.keep(self.e.room, replace(draft, awaiting=awaiting))
            return self.ask(offer, asked, again=False, hint=hint)
        carded = with_card(draft)
        await self.port.keep(self.e.room, carded)
        self.journal("workflow.card", {"workflow": offer.workflow, "hash": carded.hash})
        return self.card(offer, carded)

    async def begin(self, offer: Offer) -> str | None:
        d = await _decide(self.ctx, f"workflow:{offer.workflow}")
        if d.outcome is Outcome.DENY:
            return None
        if d.outcome is not Outcome.NEEDS_APPROVAL:
            self.journal("workflow.named", {"workflow": offer.workflow, "code": d.code})
            return self.say(ONLY_NAMED, title=offer.title)
        e = self.e
        draft = Draft(
            workflow=offer.workflow,
            pin=offer.pin,
            key=key_of(self.ctx.assistant, e.room, e.message_id, offer.workflow),
            expires=self.now + LIFETIME_S,
        )
        self.journal("workflow.proposed", {"workflow": offer.workflow, "by": "person"})
        draft = await self.read(offer, draft, rest_of(self.text, offer))
        return await self.advance(offer, draft, hint=True)

    async def fresh(self) -> str | None:
        if (await _decide(self.ctx, "")).outcome is Outcome.DENY:
            return None  # switched off or stopped: nothing is looked up
        hits = match(self.text, await self.offers() or [])
        if not hits:
            return None
        if len(hits) == 1:
            return await self.begin(hits[0])
        names = tuple(o.workflow for o in hits)
        waiting = Draft(awaiting=CHOICE, candidates=names, expires=self.now + LIFETIME_S)
        await self.port.keep(self.e.room, waiting)
        return self.choose(hits)

    def choose(self, offers: list[Offer]) -> str:
        choices = ", ".join(f"{i}) {o.title}" for i, o in enumerate(offers, 1))
        return f"{self.say(CHOOSE, choices=choices)} {self.say(STOP_HINT)}"

    async def chosen(self, draft: Draft) -> str | None:
        by_name = {o.workflow: o for o in await self.offers() or []}
        offers = [by_name[n] for n in draft.candidates if n in by_name]
        pick = int(self.text) if self.text.isdigit() else 0
        if not offers:
            await self.drop()
            return self.say(CHANGED)
        if not 1 <= pick <= len(offers):
            return self.choose(offers)
        await self.drop()
        return await self.begin(offers[pick - 1])

    async def gone(self) -> LaneAnswer:
        await self.drop("workflow.refused", code="ASSIST-WORKFLOW-CHANGED")
        return self.say(CHANGED), True

    async def value(self, draft: Draft) -> LaneAnswer:
        offer = await self.offer(draft)
        if offer is None:
            return await self.gone()
        open_fields = missing(offer, draft)
        if self.text.endswith("?"):
            # A question is no value: the planner answers it, the start waits.
            labels = ", ".join(f.label for f in open_fields)
            return self.say(WAITS_VALUES, title=offer.title, fields=labels), False
        if draft.awaiting == MANY:
            filled = await self.read(offer, draft, self.text)
            # Nothing found in the answer: the first field is asked alone.
            alone = filled.values == draft.values
            return await self.advance(offer, filled, alone=alone), True
        f = next((x for x in offer.fields if x.name == draft.awaiting), None)
        if f is None:
            return await self.gone()
        word = None if f.kind == "boolean" else decision_of(self.text)
        if word == "no":
            await self.drop("workflow.cancelled")
            return self.say(CANCELLED), True
        # A bare yes answers no question about a text or a number.
        v = None if word else parse_value(f, self.text)
        if v is None:
            return self.ask(offer, (f,), again=True, hint=False), True
        return await self.advance(offer, replace(draft, values={**draft.values, f.name: v})), True

    async def carded(self, draft: Draft, word: str | None) -> LaneAnswer:
        """A message while the card waits: the yes, a changed value or something else."""
        offer = await self.offer(draft)
        if offer is None:
            return await self.gone()
        if word == "yes" and not draft.aside:
            return await self.confirm(offer, draft), True
        change = None if word else change_of(offer.fields, self.text)
        if word == "yes" or change:
            # A value that does not fit changes nothing: the card comes as it was.
            fits = change is not None and change[1] is not None
            values = (
                {**draft.values, change[0].name: change[1]} if change and fits else draft.values
            )
            return await self.advance(offer, replace(draft, values=values)), True
        # Another subject: the planner answers. A later yes could mean that
        # answer, so it shows the card again instead of starting.
        await self.port.keep(self.e.room, replace(draft, aside=True))
        return self.say(WAITS_YES, title=offer.title), False

    async def confirm(self, offer: Offer, draft: Draft) -> str:
        if not hmac.compare_digest(bound(draft), draft.hash):
            await self.drop("workflow.refused", code="ASSIST-WORKFLOW-CHANGED")
            return self.say(CHANGED)
        d = await _decide(self.ctx, f"workflow:{offer.workflow}")
        if d.outcome is not Outcome.NEEDS_APPROVAL:
            await self.drop("workflow.refused", code=d.code)
            return self.say(NOT_STARTED, title=offer.title, code=d.code)
        self.journal("workflow.confirmed", {"workflow": offer.workflow, "hash": draft.hash})
        await self.port.keep(self.e.room, None)  # a card confirms once
        try:
            run = await self.port.start(draft)
        except WorkflowError as exc:
            self.journal("workflow.refused", {"code": exc.code})
            return self.say(NOT_STARTED, title=offer.title, code=exc.code)
        self.journal("workflow.started", {"workflow": offer.workflow, "run": run})
        return self.say(STARTED, title=offer.title, run=run)

    async def run(self) -> LaneAnswer:
        draft = await self.port.draft(self.e.room)
        word = decision_of(self.text)
        if draft is not None and draft.expires <= self.now:
            await self.drop("workflow.expired")
            if word is not None:
                return self.say(EXPIRED), True
            draft = None
        if draft is None:
            text = await self.fresh()
            return text, text is not None
        boolean_answer = draft.awaiting not in (CHOICE, CONFIRM, MANY)
        if word == "cancel" or (word == "no" and not boolean_answer):
            await self.drop("workflow.cancelled")
            return self.say(CANCELLED), True
        if draft.awaiting == CHOICE:
            text = await self.chosen(draft)
            return text, text is not None
        if draft.awaiting == CONFIRM:
            return await self.carded(draft, word)
        if match(self.text, await self.offers() or []):
            # The person asks for a workflow anew: the open request gives way.
            await self.drop("workflow.cancelled")
            text = await self.fresh()
            return text, text is not None
        return await self.value(draft)


def _shown(value: object, lang: str) -> str:
    if isinstance(value, bool):
        return translate("yes" if value else "no", lang)
    return str(value)


async def workflow_turn(  # noqa: PLR0913 - the turn's event, context and ports
    e: ChannelEvent,
    ctx: TurnContext,
    port: WorkflowPort,
    journal: Journal,
    now: float,
    *,
    reader: Reader | None = None,
) -> LaneAnswer:
    """The lane's sentence and whether it answers the message.

    A sentence that does not answer it is a note that a start keeps waiting;
    the planner then answers what the person asked.
    """
    return await _Lane(e, ctx, port, journal, now, reader=reader).run()
