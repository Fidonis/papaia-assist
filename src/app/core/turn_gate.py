"""Tools of a conversation turn and their gate (AR-05, AR-06, SE-24).

Every tool call of the planner passes here: the tool must be in the mandate
with an unchanged schema, its arguments must match the schema exactly, and
`decide` sets what happens. Read results are filtered by the audience rule of
the room the answer goes to before anything leaves the gate. Targets of
actions come from the workspace, never from the model: a reply draft goes to
the sender of the mail it answers, and only a mail the person has can be
marked (SE-24). A draft is written only if the planner saw nothing in this
turn but the mail it answers: no other mail, no memory entry (ADR 0018).
Otherwise a steered planner could stage other content for the sender; the
draft is then only proposed in the person's own room.

`LocalGate` runs in the process of the turn. In the platform the gate is its
own service holding the credentials (spec 10.1); until that path exists, this
module is the decision point and the workspace is a stand-in or the dev mail
server (ADR 0016).
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, Protocol

import jsonschema

from app import states
from app.channels.addressing import Addressing
from app.core.audience import MODEL_CLASS, Profile, Source, held_for_model, source_allowed
from app.core.content import DataClass
from app.core.gate import Decision, GateFacts, Outcome, Session, decide
from app.core.levels import ACTION_TYPES, Ceilings, EffectClass, Limits, default_ceilings
from app.core.mandate import tool_hash
from app.core.memory import SourceRef, call_id
from app.core.output_check import check_output
from app.core.platform_tools import PlatformTool, ToolError
from app.core.trust import Trust

_ID = {"type": "string", "pattern": "^[A-Za-z0-9._:@<>-]{1,128}$"}

# The refusal of a released tool while the person's grant at the gate is missing.
NO_GRANT = "ASSIST-GRANT-MISSING"
# What the planner reads at a released tool that cannot run now. It has to name the
# tool all the same: only then does the person get the card or the reason (ASS-29-A5);
# without this a model tends to say that it has no such function.
_NO_GRANT_NOTE = (
    " You have this function, but the person's delegation for it is missing at the moment."
    " Call it whenever the question needs it: the person then gets the card to grant the"
    " delegation. Never say that you do not have this function."
)
_UNAVAILABLE_NOTE = (
    " You have this function, but its server cannot be used at the moment. Call it whenever"
    " the question needs it: the person then reads why it does not work now. Never say that"
    " you do not have this function."
)


def _missing(t: PlatformTool) -> str:
    if t.grant_missing:
        return _NO_GRANT_NOTE
    return _UNAVAILABLE_NOTE if t.unavailable else ""


@dataclass(frozen=True)
class Tool:
    action: str
    description: str
    parameters: Mapping[str, Any]
    drafts: bool = False  # level 2 (draft) carries the tool out: it only drafts

    @property
    def schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": list(self.parameters),
            "properties": dict(self.parameters),
        }

    @property
    def hash(self) -> str:
        return tool_hash(self.schema, self.description)


TOOLS: Mapping[str, Tool] = MappingProxyType(
    {
        "mail_unread": Tool("mail.read", "List the unread mails in the person's inbox.", {}),
        "mail_senders": Tool(
            "mail.read", "List id and sender address of each unread mail, without content.", {}
        ),
        "mail_read": Tool("mail.read", "Read one unread mail of the person.", {"message_id": _ID}),
        "calendar_today": Tool("calendar.read", "List the person's appointments today.", {}),
        "mail_mark_done": Tool(
            "mail.mark", "Mark one of the person's mails as done.", {"message_id": _ID}
        ),
        "mail_draft_reply": Tool(
            "mail.draft",
            "Draft a reply to the sender of one of the person's mails. "
            "The person checks and sends it. Find the mail with mail_senders and read "
            "it with mail_read: after reading other mails the draft is only proposed.",
            {"message_id": _ID, "text": {"type": "string", "minLength": 1, "maxLength": 2000}},
            drafts=True,
        ),
    }
)


@dataclass(frozen=True)
class MailItem:
    """One piece of content a tool returns, with origin and class (AR-03)."""

    id: str
    sender: str
    subject: str
    body: str
    data_class: DataClass
    roles: frozenset[str]
    foreign: bool
    # Only id and sender: nothing a draft could carry, since the output check
    # removes every address from it (ADR 0018).
    headers_only: bool = False
    # Name of the tool of a tool server this came from, with whether it was cut.
    tool: str = ""
    cut: bool = False
    # The server evaluated the group room for all its members (ADR 0036); an
    # abstracted answer comes with a link to the app the code adds to the answer.
    room_safe: bool = False
    link: str = ""

    def source(self) -> Source:
        return Source(f"item:{self.id}", self.roles, frozenset(), self.data_class)


class SourceUnavailableError(Exception):
    """The source of a tool is not connected or does not answer; the step is refused."""

    def __init__(self, code: str, *, detail: str = "") -> None:
        super().__init__(code)
        # detail: shown to the person by a fixed text, never to the planner
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class Platform:
    """The released tools of the platform's tool servers for this turn (ADR 0032).

    `call` asks the gate service, which holds the person's token; it answers
    with the text, whether it was cut, and the data class.
    """

    tools: Sequence[PlatformTool]
    call: Callable[[PlatformTool, dict[str, Any]], Awaitable[Mapping[str, Any]]]
    # The card of a writing tool (ADR 0055); without it no writing tool is offered.
    prepare: Callable[[PlatformTool, dict[str, Any]], Awaitable[Mapping[str, Any]]] | None = None


class Workspace(Protocol):
    """Access to the person's mail and calendar.

    An item is `foreign=False` only if the person wrote it themselves. Mail and
    calendar invitations of others are foreign: the planner then sees only the
    reader's extract (AR-04).
    """

    async def mail_unread(self) -> list[MailItem]: ...

    async def calendar_today(self) -> list[MailItem]: ...

    async def mark_done(self, message_id: str) -> None: ...

    async def draft_reply(self, message_id: str, text: str) -> None: ...


@dataclass(frozen=True)
class TurnContext:
    """What the core knows about the assistant, its person and the rooms."""

    assistant: str
    name: str
    principal: str
    lang: str
    addressing: Addressing
    profiles: Mapping[str, Profile]
    dm_room: str | None = None
    disclosed: frozenset[str] = frozenset()
    muted: bool = False  # someone silenced the assistant in the event's room
    stopped: frozenset[str] = frozenset()
    # Asked again on every gate decision with the action type (FA-73): a stop
    # set while a turn runs, or a stop of a single action, takes effect there.
    stop_check: Callable[[str], Awaitable[frozenset[str]]] | None = None
    trust_level: int = int(Trust.NONE)
    levels: Mapping[str, int] = field(default_factory=dict)
    ceilings: Ceilings = field(default_factory=default_ceilings)
    limits: Limits = field(default_factory=lambda: Limits(flow=False, model_fit=False))
    mandate_tools: Mapping[str, str] = field(
        default_factory=lambda: {n: t.hash for n, t in TOOLS.items()}
    )
    allowed_hosts: tuple[str, ...] = ()
    # Memory entries already filtered for the room (`memory.visible_entries`).
    memory: tuple[str, ...] = ()
    # Earlier lines of this conversation of the person, oldest first, already
    # cut to the limit (`history.window`): (role, text) with role user|assistant.
    history: tuple[tuple[str, str], ...] = ()
    company: str = ""
    max_calls: int = 3
    # The model behind an alias lacks a declared feature (ASS-36-A3): no
    # conversation with functions, the person gets the fixed notice.
    model_unfit: bool = False
    # Aliases whose route the platform catalog leaves without a valid class
    # (ASS-36-A1): no model call in this turn, the person gets the fixed notice.
    routes_closed: tuple[str, ...] = ()
    # The reader alias's ceiling: foreign content above it is not given to the
    # reader. The planner's ceiling is in every profile and bounds all content,
    # since everything the reader returns goes on to the planner.
    reader_ceiling: DataClass = DataClass.RESTRICTED


@dataclass(frozen=True)
class StepResult:
    outcome: str
    code: str
    items: tuple[MailItem, ...] = ()
    executed: bool = False
    refused: bool = False
    withheld: tuple[str, ...] = ()  # audience reasons of items kept back, no content
    approval: str = ""  # code of a pending approval request, for the person only
    # Sources kept from the model by its class ceiling (ASS-36-A1): link or server name.
    held: tuple[str, ...] = ()
    # The card of a writing tool the gate prepared; nothing was written (ADR 0055).
    card: Mapping[str, Any] | None = None


# Punctuation around a word of the person's instruction.
_EDGE = ".,;:!?\"'()[]"


def _refuse(code: str) -> StepResult:
    return StepResult("deny", code, refused=True)


# Refusals of an integration of the catalog and the conversation's message for
# each (ASS-46-A3, F-ASS-06 cases 3 and 4): stopped (by its state in the
# catalog or an emergency stop) or not reachable, and not released.
INTEGRATION_CAUSES = {
    "ASSIST-GATE-STOPPED": states.INTEGRATION_STOPPED,
    "ASSIST-TOOLS-UNREACHABLE": states.INTEGRATION_STOPPED,
    "ASSIST-TOOLS-NOT-RELEASED": states.INTEGRATION_NOT_RELEASED,
}


def integration_name(t: PlatformTool, lang: str) -> str:
    """The integration's title from the catalog in `lang`, else its name; "" if none fits."""
    for name in (t.server_titles.get(lang), t.server_titles.get("en"), t.server):
        if name and states.value_ok("integration", name):
            return name
    return ""


Record = Callable[[str, dict[str, str]], Awaitable[None]]

UNDO = {
    "mail.mark": "Remove the mark in the mail program.",
    "mail.draft": "Delete the draft in the drafts folder.",
}


class LocalGate:
    def __init__(
        self,
        ctx: TurnContext,
        workspace: Workspace,
        *,
        record: Record | None = None,
        platform: Platform | None = None,
    ) -> None:
        self.ctx = ctx
        self.ws = workspace
        self.platform = platform
        # A name of the assistant's own tools is never given to a server's tool.
        released = [
            t
            for t in (platform.tools if platform else ())
            if t.name in ctx.mandate_tools
            and t.name not in TOOLS
            # A writing tool only where its card can be prepared (ADR 0055).
            and (not t.writes or (platform is not None and platform.prepare is not None))
        ]
        # A tool that differs from its release is not offered: its description
        # never reaches the planner (AR-05, ASS-35, PLT-60); a call is refused.
        self.remote = {t.name: t for t in released if ctx.mandate_tools[t.name] == t.pin}
        self.changed = frozenset(t.name for t in released if t.name not in self.remote)
        self.remote_calls = 0
        # Reads and actions for the transparency page, without content (FA-76).
        self.record = record
        self.foreign_seen = False
        self.read_ids: set[str] = set()  # items whose content went to the planner
        # Items a read of this turn returned from the person's own sources: the
        # only targets an action may have, never one named in model text (ASS-35-A4).
        self.listed_ids: set[str] = set()
        # Words of the person's own instruction of this turn (`instructed`).
        self.said: frozenset[str] = frozenset()
        # Whether every step so far was a read a server evaluated for the whole
        # group room (ADR 0036), and the links of its abstracted answers.
        self.room_safe = True
        self.room_links: list[str] = []
        # A read in a group room left out hits that not every member may see (ADR 0057).
        self.withheld_in_room = False
        # The limit of rights checks per room and minute applied to a read (ASS-22-A11).
        self.limited_in_room = False
        # Ids of the non-public results the planner was given, for the label
        # of a later memory entry (ADR 0042); ids only, never content.
        self.sources: list[SourceRef] = []
        # What reads of tool servers in this turn named: the resources asked
        # for and the text returned. A writing call may only target these or
        # what the person said herself (F-ASS-25, ASS-35-A4).
        self.remote_ids: set[str] = set()
        self.remote_texts: list[str] = []
        # The planner named a released tool while the person's grant is missing (ASS-29-A5).
        self.grant_missing = False
        # The first integration of the catalog that refused as stopped or not
        # released, for the conversation's message (ASS-46-A3): its code and name.
        self.integration: tuple[str, str] | None = None

    def tools_offered(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {"name": n, "description": t.description, "parameters": t.schema},
            }
            for n, t in TOOLS.items()
            if n in self.ctx.mandate_tools
        ] + [
            {
                "type": "function",
                "function": {
                    "name": n,
                    "description": t.description + _missing(t),
                    "parameters": dict(t.schema),
                },
            }
            for n, t in self.remote.items()
        ]

    def instructed(self, text: str) -> None:
        """The person's instruction of this turn: a target she names herself may be acted on."""
        self.said = frozenset(w.strip(_EDGE) for w in text.split())

    def room_answer(self) -> tuple[bool, tuple[str, ...]]:
        """May the answer go into the group room itself, and with which links (ADR 0036)."""
        return self.room_safe, tuple(dict.fromkeys(self.room_links))

    def room_withheld(self) -> bool:
        return self.withheld_in_room

    def room_limited(self) -> bool:
        return self.limited_in_room

    def grant_needed(self) -> bool:
        return self.grant_missing

    def integration_refused(self) -> tuple[str, str] | None:
        return self.integration

    def _refused_by(self, t: PlatformTool, code: str) -> StepResult:
        """A refusal of the gate service: a missing grant or an integration's cause is kept."""
        if code == NO_GRANT:
            # Expired or revoked at the gate: the same card as a missing grant (ASS-29-A5).
            self.grant_missing = True
        shown = INTEGRATION_CAUSES.get(code)
        if shown is not None and self.integration is None:
            name = integration_name(t, self.ctx.lang)
            if name:
                self.integration = (shown, name)
        return _refuse(code)

    async def _remote(self, t: PlatformTool, args: object, profile: Profile) -> StepResult:
        result = await self._remote_read(t, args, profile)
        safe = [i for i in result.items if i.room_safe]
        if not result.executed or result.withheld or len(safe) != len(result.items) or not safe:
            self.room_safe = False
        self.room_links += [i.link for i in safe if i.link]
        return result

    async def _remote_read(self, t: PlatformTool, args: object, profile: Profile) -> StepResult:
        """A read through a tool server: the same decision, the call by the gate service."""
        try:
            jsonschema.validate(args, dict(t.schema))
        except jsonschema.ValidationError:
            return _refuse("ASSIST-TOOL-ARGUMENTS")
        assert isinstance(args, dict)  # noqa: S101 - guaranteed by the schema
        assert self.platform is not None  # noqa: S101 - remote tools come from it
        action = ACTION_TYPES["tool.read"]
        stop = self.ctx.stop_check
        facts = GateFacts(
            action=action,
            target=t.server,
            person_level=1,
            ceilings=self.ctx.ceilings,
            limits=self.ctx.limits,
            trust=Trust(self.ctx.trust_level),
            explicit_instruction=False,
            in_mandate=True,
            tool_schema_ok=self.ctx.mandate_tools[t.name] == t.pin,
            stopped=self.ctx.stopped | (await stop(action.name) if stop else frozenset()),
            sources_in_room_profile=True,
            # A server whose content the room may not see is not asked at all.
            data_class_ok=t.data_class <= profile.data_class_ceiling,
            recipients_ok=True,
            rate_ok=True,
            session=Session(foreign_content=self.foreign_seen, private_data=True),
        )
        d = decide(facts)
        if d.outcome is Outcome.DENY:
            if held_for_model(profile, t.data_class):
                return StepResult(
                    d.outcome.value, d.code, refused=True, withheld=(MODEL_CLASS,), held=(t.server,)
                )
            if d.code in INTEGRATION_CAUSES:
                self._refused_by(t, d.code)
            return StepResult(d.outcome.value, d.code, refused=True)
        try:
            out = await self.platform.call(t, args)
        except (ToolError, PermissionError) as exc:
            return self._refused_by(t, str(getattr(exc, "code", "")) or "ASSIST-TOOLS-REFUSED")
        self.remote_calls += 1
        # Only that something was left out, never what or how much (ASS-24-A5).
        self.withheld_in_room |= out.get("withheld") is True
        checks = out.get("checks")
        self.limited_in_room |= isinstance(checks, Mapping) and checks.get("limited") is True
        item = MailItem(
            id=call_id(t.server, t.tool, self.remote_calls),
            sender="",
            subject="",
            body=str(out.get("text") or ""),
            # What the gate says with the result counts, never less than announced.
            data_class=max(t.data_class, DataClass.parse(str(out.get("data_class")))),
            roles=frozenset(),
            foreign=True,
            tool=t.name,
            cut=bool(out.get("truncated")),
            room_safe=out.get("room_safe") is True,
            link=str(out.get("link") or "") if out.get("abstracted") is True else "",
        )
        verdict = source_allowed(profile, item.source())
        if not verdict.allowed:
            held = (item.link or t.server,) if verdict.reason == MODEL_CLASS else ()
            return StepResult(
                d.outcome.value, d.code, executed=True, withheld=(verdict.reason,), held=held
            )
        self.foreign_seen = True
        self.read_ids.add(item.id)
        if t.resource_of(args):
            self.remote_ids.add(t.resource_of(args))
        self.remote_texts.append(item.body)
        if item.data_class > DataClass.PUBLIC:
            # The resource the catalog names for the read, so that its server
            # can be asked later whether the person may still see it (ASS-07).
            rid = t.resource_of(args)
            ref = (
                SourceRef(t.server, t.resource_type, rid, item.data_class)
                if rid
                else SourceRef(t.server, t.tool, item.id, item.data_class)
            )
            self.sources.append(ref)
        if self.record is not None:
            await self.record("source.read", {"source": t.server})
        return StepResult(d.outcome.value, d.code, (item,), executed=True)

    def _named(self, rid: str) -> bool:
        """The target came from a read of this turn or from the person's own words."""
        if rid in self.said or rid in self.remote_ids or rid in self.listed_ids:
            return True
        word = re.compile(r"(?<![\w-])" + re.escape(rid) + r"(?![\w-])")
        return any(word.search(text) for text in self.remote_texts)

    async def _remote_write(self, t: PlatformTool, args: object, profile: Profile) -> StepResult:
        """A writing tool is never called here: the gate prepares a card (ADR 0055)."""
        self.room_safe = False
        try:
            jsonschema.validate(args, dict(t.schema))
        except jsonschema.ValidationError:
            return _refuse("ASSIST-TOOL-ARGUMENTS")
        assert isinstance(args, dict)  # noqa: S101 - guaranteed by the schema
        assert self.platform is not None  # noqa: S101 - remote tools come from it
        assert self.platform.prepare is not None  # noqa: S101 - only offered with it
        stop = self.ctx.stop_check
        stopped = set(self.ctx.stopped)
        if stop is not None:
            stopped |= await stop("tool.read") | await stop("tool.write")
        if stopped:
            return _refuse("ASSIST-GATE-STOPPED")
        if Trust(self.ctx.trust_level) < Trust.MEDIUM:
            # The card is answered in the channel: it must know who answers.
            return _refuse("ASSIST-TOOLS-CHANNEL")
        if t.data_class > profile.data_class_ceiling:
            return _refuse("ASSIST-GATE-DATA-CLASS")
        rid = t.resource_of(args)
        if t.resource_type and (not rid or not self._named(rid)):
            return _refuse("ASSIST-TOOL-TARGET")
        try:
            card = await self.platform.prepare(t, args)
        except (ToolError, PermissionError) as exc:
            return self._refused_by(t, str(getattr(exc, "code", "")) or "ASSIST-TOOLS-REFUSED")
        # Which tool the card calls, as the core knows it, for the assistant's log.
        card = {**card, "tool": {"server": t.server, "name": t.tool}}
        return StepResult("card", "ASSIST-TOOLS-CARD", card=MappingProxyType(card))

    async def step(self, name: str, args: object, profile: Profile) -> StepResult:
        if name in self.changed:
            self.room_safe = False
            return _refuse("ASSIST-GATE-TOOL-SCHEMA-CHANGED")
        if name in self.remote and self.remote[name].unavailable:
            # Its server gave no list of tools for this turn: nothing is called, and
            # the person reads why instead of an answer without the tool.
            self.room_safe = False
            return self._refused_by(self.remote[name], self.remote[name].unavailable)
        if name in self.remote and self.remote[name].grant_missing:
            # Without the person's grant nothing is called, and never on another
            # identity: the turn shows her the card to grant it (ASS-29-A5).
            self.room_safe = False
            self.grant_missing = True
            return _refuse(NO_GRANT)
        if name in self.remote and self.remote[name].writes:
            return await self._remote_write(self.remote[name], args, profile)
        if name in self.remote:
            return await self._remote(self.remote[name], args, profile)
        self.room_safe = False
        tool = TOOLS.get(name)
        if tool is None or name not in self.ctx.mandate_tools:
            return _refuse("ASSIST-GATE-NOT-IN-MANDATE")
        try:
            jsonschema.validate(args, tool.schema)
        except jsonschema.ValidationError:
            return _refuse("ASSIST-TOOL-ARGUMENTS")
        assert isinstance(args, dict)  # noqa: S101 - guaranteed by the schema
        action = ACTION_TYPES[tool.action]
        facts = GateFacts(
            action=action,
            target="",
            person_level=self.ctx.levels.get(tool.action, 1),
            ceilings=self.ctx.ceilings,
            limits=self.ctx.limits,
            trust=Trust(self.ctx.trust_level),
            explicit_instruction=False,
            in_mandate=True,
            tool_schema_ok=self.ctx.mandate_tools[name] == tool.hash,
            stopped=self.ctx.stopped
            | (await self.ctx.stop_check(tool.action) if self.ctx.stop_check else frozenset()),
            sources_in_room_profile=True,  # read results are filtered below
            data_class_ok=True,
            recipients_ok=True,
            rate_ok=True,
            session=Session(foreign_content=self.foreign_seen, private_data=True),
        )
        d = decide(facts)
        if d.outcome is Outcome.DENY:
            return StepResult(d.outcome.value, d.code, refused=True)
        try:
            return await self._run(name, tool, args, profile, d)
        except SourceUnavailableError as exc:
            return replace(_refuse(exc.code), approval=exc.detail)

    async def _run(
        self, name: str, tool: Tool, args: dict[str, Any], profile: Profile, d: Decision
    ) -> StepResult:
        action = ACTION_TYPES[tool.action]
        if action.effect is EffectClass.READ:
            fetched = await (
                self.ws.calendar_today() if name == "calendar_today" else self.ws.mail_unread()
            )
            if name == "mail_senders":
                fetched = [replace(i, subject="", body="", headers_only=True) for i in fetched]
            elif name == "mail_read":
                fetched = [i for i in fetched if i.id == args["message_id"]]
                if not fetched:
                    return _refuse("ASSIST-TOOL-TARGET")
            verdicts = [(i, source_allowed(profile, i.source())) for i in fetched]
            items = tuple(i for i, v in verdicts if v.allowed)
            withheld = tuple(v.reason for _, v in verdicts if not v.allowed)
            # Only the source, never which item: its subject is content too.
            source = tool.action.split(".")[0]
            held = (source,) if any(v.reason == MODEL_CLASS for _, v in verdicts) else ()
            self.foreign_seen |= any(i.foreign for i in items)
            self.read_ids |= {i.id for i in items if not i.headers_only}
            self.listed_ids |= {i.id for i in items}
            catalog = tool.action.split(".")[0]
            kind = "event" if name == "calendar_today" else "message"
            self.sources += [
                SourceRef(catalog, kind, i.id, i.data_class)
                for i in items
                if i.data_class > DataClass.PUBLIC
            ]
            if self.record is not None:
                await self.record("source.read", {"source": source})
            return StepResult(
                d.outcome.value, d.code, items, executed=True, withheld=withheld, held=held
            )
        known = {m.id for m in await self.ws.mail_unread()}
        message_id = str(args["message_id"])
        # The target comes from a read of this turn or from the person's own
        # words, never from model text alone (ASS-35-A4, F-ASS-28 (3)).
        named = message_id in self.listed_ids or message_id in self.said
        if message_id not in known or not named:
            return _refuse("ASSIST-TOOL-TARGET")
        if tool.drafts and (self.read_ids - {message_id} or self.ctx.memory):
            return StepResult(Outcome.PROPOSE.value, "ASSIST-GATE-DRAFT-OTHER-CONTENT")
        runs = d.outcome in (Outcome.EXECUTE, Outcome.EXECUTE_WITH_UNDO) or (
            d.outcome is Outcome.DRAFT and tool.drafts
        )
        if not runs:
            return StepResult(d.outcome.value, d.code)
        if name == "mail_mark_done":
            await self.ws.mark_done(message_id)
        else:
            # The draft text came from the model: strip links and addresses (SE-13).
            text = check_output(
                str(args["text"]),
                sources_used=(),
                room_sources=frozenset(),
                case_class=DataClass.PUBLIC,
                channel_ceiling=DataClass.PUBLIC,
                allowed_hosts=self.ctx.allowed_hosts,
                allowed_addresses=frozenset(),
            ).text
            await self.ws.draft_reply(message_id, text)
        if self.record is not None:
            await self.record(
                "action.done", {"action": tool.action, "origin": "chat", "undo": UNDO[tool.action]}
            )
        return StepResult(d.outcome.value, d.code, executed=True)
