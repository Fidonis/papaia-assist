"""Processing in assist-core: stored events become turns, answers go out (spec 10.2).

`Worker` takes events in the order they arrive within one room; rooms run side
by side in a bounded pool, so a slow answer to one person does not hold up
another (ASS-01-A3). The inlet hands it every new event after storing it; on
start it drains what the inbox still holds (NF-09).
An event is marked done only after its answers were handed to the channel
provider, each with the turn's key, so a repeat after a crash sends nothing
twice (FA-06). There is no polling: the worker waits on a queue (FA-61).

`PersonRuntimes` serves every person of the installation with one worker
(ASS-01): the person and her roles come from each signed event, never from the
environment, and each person gets a `Runtime` of her own.

`Runtime` builds the turn context for one person's assistant from the event: the room
profile from the members the provider reported with the event (SE-10), the
direct room of the person (ADR 0007), the active stops (FA-73) and which rooms
have seen the disclosure (FA-05).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

import httpx
from papaia_kit.correlation import new_correlation_id

from app.auth.audit import AuditLog
from app.channels.addressing import Addressing
from app.channels.codec import (
    DirectRoom,
    EventPerson,
    decode_event,
    encode_send,
    encode_typing_off,
    event_memory,
    event_person,
    signed,
)
from app.channels.contract import ChannelEvent, ContractError
from app.channels.outbound import SendOutcome
from app.channels.web import CHANNEL as WEB_CHANNEL
from app.core import memory_log
from app.core.app_draft import DraftPort, PendingDrafts
from app.core.audience import Member, Profile, Room, for_model, room_profile
from app.core.content import DataClass
from app.core.group_rooms import room_of_channel
from app.core.history import DEFAULT_MAX_LINES, HistoryPort, window
from app.core.levels import Ceilings, Limits, default_ceilings
from app.core.memory import (
    LearningMode,
    MemoryEntry,
    SourceRef,
)
from app.core.memory_capture import Capture, PendingCards
from app.core.memory_select import (
    CHECK_BATCH,
    CHECK_MAX_AGE_S,
    PER_STEP_DEFAULT,
    Check,
    SourceKey,
    effective_entries,
    key_of,
    revoked,
    to_check,
)
from app.core.platform_tools import PlatformTool, RoomContext, ToolError, room_of
from app.core.reminder_intents import ReminderActs
from app.core.retention import LeaverPolicy, MemoryPolicy
from app.core.room_checks import Question, RoomChecks, room_key
from app.core.room_intents import RoomActs
from app.core.shared import READ, Shared
from app.core.trust import Trust
from app.core.turn import PlannerPort, ReaderPort, TurnPorts, TurnResult, handle_message
from app.core.turn_gate import TOOLS, LocalGate, Platform, TurnContext, Workspace
from app.core.usage import CONVERSATIONS, UsageCounter
from app.core.usage import count as usage_count
from app.core.workflow_start import WorkflowPort
from app.core.write_card import PendingWrites, WriteCards
from app.errors import message
from app.models.capability import Capability
from app.models.routes import RouteCeilings, RoutePort
from app.ops.erasure import LEAVER, PERSON_REQUEST
from app.states import TURN_FAILED

Journal = Callable[[str, dict[str, Any]], None]

# How long the erasure of a leaver waits for the end of the sessions at the provider.
LEAVE_TRIES_S = 7 * 86_400.0


class ErasureLines(Protocol):
    """The journal lines of the core's deletions, written by assist-api (ADR 0048).

    Each call returns once the line is written and raises otherwise; the caller
    deletes only after it returned (`app.ops.erasure_link.ApiErasure`).
    """

    async def memory(self, person: str, entry_id: int, *, reason: str) -> None: ...

    async def memory_all(self, person: str, *, reason: str) -> None: ...

    async def reminders_all(self, person: str, *, reason: str) -> None: ...


# Signed event at the inlet that starts the retention run (ASS-11). The time
# comes from outside, from the schedule of Flow (FA-61); the core keeps no timer.
RETENTION_TYPE = "papaia.assist.retention.tick.v1"
# The service account named in the audit rows of what the core does for the person.
SERVICE = "assist-core"
# Conversations computed side by side at most (spec F-ASS-02 item 7).
POOL_DEFAULT = 8
# Persons whose runtime stays in memory; the least recently served goes first.
PERSONS_KEPT = 1024
# Why an event is not taken as a person's (ASS-01): no person, another person
# than its sender, or a source the core does not know.
NO_PERSON = "ASSIST-CORE-EVENT-PERSON"
FOREIGN = "ASSIST-CORE-EVENT-FOREIGN"
UNKNOWN_SOURCE = "ASSIST-CORE-EVENT-SOURCE"


class WorkerInbox(Protocol):
    async def pending(self) -> list[dict[str, Any]]: ...

    async def done(self, source: str, event_id: str) -> None: ...


class ChannelSender(Protocol):
    async def send(  # noqa: PLR0913 - a send with its optional parts
        self,
        room: str,
        text: str,
        key: str,
        *,
        code: str = "",
        card: str = "",
        label: str = "",
        action: Mapping[str, Any] | None = None,
        params: Mapping[str, str] | None = None,
    ) -> SendOutcome: ...

    async def stop_typing(self, room: str, key: str) -> None: ...


# Turns of a room whose shown sources label a new memory entry, at least,
# whatever the model history holds (ASS-06-A2, ADR 0042).
SOURCE_TURNS_MIN = 10


class TurnFn(Protocol):
    """One turn; `room_memory` are the entries a group room of the window sent (ADR 0058)."""

    def __call__(
        self,
        e: ChannelEvent,
        members: tuple[str, ...],
        dm: DirectRoom | None,
        /,
        *,
        room_memory: tuple[str, ...] = (),
    ) -> Awaitable[TurnResult]: ...


class Worker:
    """Turns stored events into answers; `persons` serves every person (ASS-01).

    With `persons`, each event's own runtime computes its turn and asks for
    stops; `turn` and `silenced` are then not used. Without it, `turn` serves
    one fixed configuration (tests and the stand-in).
    """

    def __init__(  # noqa: PLR0913 - the worker with its optional parts
        self,
        inbox: WorkerInbox,
        turn: TurnFn | None,
        sender: ChannelSender,
        journal: Journal,
        *,
        silenced: Callable[[], Awaitable[bool]] | None = None,
        housekeeping: Callable[[], Awaitable[object]] | None = None,
        persons: PersonRuntimes | None = None,
        pool: int = POOL_DEFAULT,
    ) -> None:
        if turn is None and persons is None:
            raise ValueError("a worker needs a turn or the persons' runtimes")
        if pool < 1:
            raise ValueError("the pool holds at least one conversation")
        self.inbox, self.turn, self.sender, self.journal = inbox, turn, sender, journal
        self.silenced = silenced
        self.persons = persons
        # The retention run (ASS-11): at start and on every retention event.
        self.housekeeping = housekeeping
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        # An event can be both pending at start and queued by the inlet; actions
        # such as a draft must not run twice in one process.
        self.seen: set[tuple[str, str]] = set()
        # One lane per room keeps its order; the pool bounds the lanes at work.
        self.lanes: dict[str, asyncio.Queue[dict[str, Any]]] = {}
        self.slots = asyncio.Semaphore(pool)
        self._tasks: set[asyncio.Task[None]] = set()

    def submit(self, event: dict[str, Any]) -> None:
        self.queue.put_nowait(event)

    async def drain(self) -> None:
        """Process everything the inbox still holds (start and tests)."""
        for event in await self.inbox.pending():
            await self.process(event)

    async def serve(self) -> None:
        await self.housekeep()
        await self.drain()
        try:
            while True:
                self._dispatch(await self.queue.get())
        finally:
            for task in list(self._tasks):
                task.cancel()

    def _dispatch(self, event: dict[str, Any]) -> None:
        """Into the lane of the event's room; a new lane starts its own task."""
        data = event.get("data")
        key = str(data.get("room", "")) if isinstance(data, dict) else ""
        lane = self.lanes.get(key)
        if lane is not None:
            lane.put_nowait(event)
            return
        lane = self.lanes[key] = asyncio.Queue()
        lane.put_nowait(event)
        task = asyncio.create_task(self._run_lane(key, lane))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run_lane(self, key: str, lane: asyncio.Queue[dict[str, Any]]) -> None:
        try:
            while not lane.empty():
                event = lane.get_nowait()
                async with self.slots:
                    try:
                        await self.process(event)
                    except Exception as exc:  # noqa: BLE001 - the lane goes on
                        self.journal("worker.failed", {"error": type(exc).__name__})
        finally:
            # No await between the last look and this: nothing is left behind.
            if self.lanes.get(key) is lane:
                del self.lanes[key]

    async def housekeep(self) -> None:
        if self.housekeeping is None:
            return
        try:
            await self.housekeeping()
        except Exception as exc:  # noqa: BLE001 - the next event tries again
            self.journal("retention.failed", {"error": type(exc).__name__})

    async def process(self, event: dict[str, Any]) -> None:
        source, eid = str(event.get("source", "")), str(event.get("id", ""))
        if (source, eid) in self.seen:
            return
        self.seen.add((source, eid))
        if event.get("type") == RETENTION_TYPE:
            await self.housekeep()
            await self.inbox.done(source, eid)
            return
        try:
            e, members, dm = decode_event(event)
        except ContractError as exc:
            self.journal("worker.refused", {"code": exc.code})
            await self.inbox.done(source, eid)
            return
        turn, silenced, lang = self.turn, self.silenced, "de"
        if self.persons is not None:
            runtime = await self.persons.runtime_for(event, e)
            if runtime is None:
                await self.sender.stop_typing(e.room, f"typing-{eid}")
                await self.inbox.done(source, eid)
                return
            turn, silenced, lang = runtime.turn, runtime.silenced, runtime.cfg.lang
        assert turn is not None  # noqa: S101 - checked when the worker was made
        answered = False
        try:
            result = await turn(e, members, dm, room_memory=event_memory(event))
            answered = any(o.room == e.room for o in result.outgoing)
            for o in result.outgoing:
                if silenced is not None and await silenced():
                    self.journal("worker.stopped", {})
                    break
                if o.action:
                    # A wish for a group room of the window carries no code or card.
                    outcome = await self.sender.send(o.room, o.text, o.key, action=o.action)
                else:
                    outcome = await self.sender.send(
                        o.room,
                        o.text,
                        o.key,
                        code=o.code,
                        card=o.card,
                        label=o.label if o.card else "",
                        params=o.params,
                    )
                self.journal("worker.sent", {"outcome": outcome.value})
        except Exception as exc:  # noqa: BLE001 - one broken event must not stop the worker
            # No retry: a repeated turn could act twice. The person can ask again.
            self.journal("worker.failed", {"error": type(exc).__name__})
            if e.direct and not answered:
                answered = await self._say_failed(e, eid, lang, silenced)
        if not answered:
            # The provider showed the typing indicator on receipt (NF-01); no
            # answer comes there, e.g. in a muted room (FA-03).
            await self.sender.stop_typing(e.room, f"typing-{eid}")
        await self.inbox.done(source, eid)

    async def _say_failed(
        self,
        e: ChannelEvent,
        eid: str,
        lang: str,
        silenced: Callable[[], Awaitable[bool]] | None,
    ) -> bool:
        """Tell the person in her own conversation that the step failed; True when sent."""
        try:
            if silenced is not None and await silenced():
                return False
            text = message(TURN_FAILED, lang)
            outcome = await self.sender.send(e.room, text, f"failed-{eid}", code=TURN_FAILED)
        except Exception as exc:  # noqa: BLE001 - the worker goes on
            self.journal("worker.failed", {"error": type(exc).__name__})
            return False
        self.journal("worker.sent", {"outcome": outcome.value})
        return True


class PersonRuntimes:
    """The runtime of each person, chosen by the person a signed event names (ASS-01).

    `base` holds what is the same for every person: the assistant, its account
    in the channel, the ceilings. The person, her account in the channel and her
    roles come from the event alone (spec F-ASS-02, L-A1). The inlet checked
    the signature; here the event must also come from a known source and name
    its own sender as the person. Anything else is dropped with one audit row
    that names the reason, never the person, the room or the text.
    """

    def __init__(  # noqa: PLR0913 - the persons' runtimes with their parts
        self,
        base: AssistantConfig,
        build: Callable[[AssistantConfig], Runtime],
        journal: Journal,
        *,
        sources: frozenset[str],
        audit: AuditLog | None = None,
        limit: int = PERSONS_KEPT,
    ) -> None:
        if limit < 1:
            raise ValueError("at least one person's runtime is kept")
        self.base, self.build, self.journal = base, build, journal
        self.sources, self.audit, self.limit = sources, audit, limit
        self._runtimes: dict[tuple[str, str, frozenset[str]], Runtime] = {}

    def _refuse(self, code: str) -> None:
        self.journal("worker.refused", {"code": code})
        if self.audit is not None:
            self.audit.event_refused(
                account=SERVICE, correlation_id=new_correlation_id(), code=code
            )

    def _sender_person(self, e: ChannelEvent) -> str | None:
        """Who the sender is as a person: in the window the sender id is the person."""
        if e.instance == WEB_CHANNEL:
            return e.sender_id
        return self.base.persons.get(e.sender_id)

    def config_for(self, e: ChannelEvent, person: EventPerson) -> AssistantConfig:
        """The configuration of one turn: the base with the event's person and roles."""
        return replace(
            self.base,
            principal=e.sender_id,
            person=person.id,
            # The assistant acts in its mandate; nobody else in the room is linked.
            roles={e.sender_id: person.roles, self.base.own_id: self.base.mandate},
        )

    async def runtime_for(self, event: dict[str, Any], e: ChannelEvent) -> Runtime | None:
        if str(event.get("source", "")) not in self.sources:
            self._refuse(UNKNOWN_SOURCE)
            return None
        person = event_person(event)
        if person is None:
            self._refuse(NO_PERSON)
            return None
        if self._sender_person(e) != person.id:
            self._refuse(FOREIGN)
            return None
        key = (person.id, e.sender_id, person.roles)
        runtime = self._runtimes.pop(key, None)
        if runtime is None:
            # Another account or other roles of the same person: a fresh runtime.
            for old in [k for k in self._runtimes if k[0] == person.id]:
                del self._runtimes[old]
            runtime = self.build(self.config_for(e, person))
        self._runtimes[key] = runtime  # the newest at the end
        while len(self._runtimes) > self.limit:
            del self._runtimes[next(iter(self._runtimes))]
        return runtime

    async def retention(self) -> dict[str, int]:
        """The run of ASS-11 for every person whose runtime this process holds.

        One person whose run fails is logged and does not hold up the others.
        """
        total: dict[str, int] = {}
        for runtime in list(self._runtimes.values()):
            try:
                done = await runtime.retention()
            except Exception as exc:  # noqa: BLE001 - the next run tries again
                self.journal("retention.failed", {"error": type(exc).__name__})
                continue
            for name, n in done.items():
                total[name] = total.get(name, 0) + n
        return total


class HttpChannelSender:
    """Hands an answer to the channel provider, signed as `assist-core` (AR-08)."""

    def __init__(
        self, http: httpx.AsyncClient, *, secret: str, source: str = "assist-core"
    ) -> None:
        self.http, self.secret, self.source = http, secret, source

    async def send(  # noqa: PLR0913 - a send with its optional parts
        self,
        room: str,
        text: str,
        key: str,
        *,
        code: str = "",
        card: str = "",
        label: str = "",
        action: Mapping[str, Any] | None = None,
        params: Mapping[str, str] | None = None,
    ) -> SendOutcome:
        body, headers = signed(
            encode_send(
                room,
                text,
                key,
                source=self.source,
                code=code,
                card=card,
                label=label,
                action=action,
                params=params,
            ),
            self.secret,
            now=int(time.time()),
        )
        try:
            r = await self.http.post("/send", content=body, headers=headers)
        except httpx.ConnectError:
            return SendOutcome.RETRY  # refused before delivery
        except httpx.HTTPError:
            return SendOutcome.NEEDS_REVIEW
        if r.status_code == httpx.codes.OK:
            return SendOutcome.SENT
        if r.status_code == httpx.codes.SERVICE_UNAVAILABLE:
            return SendOutcome.RETRY
        return SendOutcome.NEEDS_REVIEW

    async def stop_typing(self, room: str, key: str) -> None:
        body, headers = signed(
            encode_typing_off(room, key, source=self.source), self.secret, now=int(time.time())
        )
        # Best effort: the indicator also ends by itself after its timeout.
        with contextlib.suppress(httpx.HTTPError):
            await self.http.post("/typing", content=body, headers=headers)


@dataclass(frozen=True)
class AssistantConfig:
    assistant: str
    name: str
    principal: str
    own_id: str
    roles: Mapping[str, frozenset[str]]  # linked persons and their roles (SE-06)
    mandate: frozenset[str] = frozenset({"staff"})
    lang: str = "de"
    direct_class: DataClass = DataClass.CONFIDENTIAL
    group_class: DataClass = DataClass.INTERNAL
    # The highest class the model route may see (SE-14). Content above it is
    # neither fetched nor read: there is no second route to fall back on.
    model_class: DataClass = DataClass.RESTRICTED
    trust_level: int = int(Trust.NONE)
    levels: Mapping[str, int] = field(default_factory=dict)
    # Tools of the sources that are connected; a tool without a source would
    # let the planner answer "nothing there" instead of "not connected".
    tools: frozenset[str] = frozenset(TOOLS)
    # What the organisation allows at most (SE-21) and what is installed.
    ceilings: Ceilings = field(default_factory=default_ceilings)
    limits: Limits = field(default_factory=lambda: Limits(flow=False, model_fit=False))
    # The principal as a person of the organisation (identity of the sign-in):
    # key of the settings, the memory and the transparency page (ADR 0019).
    person: str = ""
    # Channel ids of members and their person ids (`person_id`) for the
    # member list of a group room (ADR 0036); others get a placeholder. No
    # setting fills it (ASS-01): only a channel that links its accounts to
    # persons could, and none does in this version (ADR 0060).
    persons: Mapping[str, str] = field(default_factory=dict)
    # Earlier lines of the conversation at the model call (F-ASS-03): 0 to 50.
    history_max_lines: int = DEFAULT_MAX_LINES
    # Memory entries in one model request at most (ASS-07-A5): 1 to 100.
    memory_per_step: int = PER_STEP_DEFAULT
    # Suggestions to remember (ASS-12, KANN): off unless the organisation
    # switches them on (`ASSIST_MEMORY_SUGGESTIONS`), and only in mode `ask`.
    memory_suggestions: bool = False


class Mutes(Protocol):
    async def muted(self, assistant: str, instance: str, room: str) -> bool: ...

    async def set(self, assistant: str, instance: str, room: str, *, on: bool) -> None: ...


class MemoryMutes:
    """For tests and the stand-in; `app.db.mutes.DbMutes` keeps them across restarts."""

    def __init__(self) -> None:
        self.rooms: set[tuple[str, str, str]] = set()

    async def muted(self, assistant: str, instance: str, room: str) -> bool:
        return (assistant, instance, room) in self.rooms

    async def set(self, assistant: str, instance: str, room: str, *, on: bool) -> None:
        key = (assistant, instance, room)
        (self.rooms.add if on else self.rooms.discard)(key)


class CapabilityPort(Protocol):
    """`app.models.capability.CapabilityCheck`: the probed state of the aliases."""

    async def current(self) -> Capability: ...


# A read or a card of the turn through the gate.
Call = Callable[[PlatformTool, dict[str, Any]], Awaitable[Mapping[str, Any]]]


class PlatformPort(Protocol):
    """The person's released tools of the platform's tool servers (ADR 0032)."""

    async def offered(self) -> list[PlatformTool]: ...

    async def call(
        self,
        tool: PlatformTool,
        args: dict[str, Any],
        room: RoomContext | None = None,
        *,
        question: Question | None = None,
    ) -> Mapping[str, Any]: ...

    async def prepare(self, tool: PlatformTool, args: dict[str, Any]) -> Mapping[str, Any]: ...

    async def confirm(self, card: str) -> Mapping[str, Any]: ...


class SourceCheckPort(Protocol):
    """`check_access` of a tool server for the person, through the gate (ADR 0046)."""

    async def check(self, server: str, resources: list[tuple[str, str]]) -> list[bool]: ...


class Runtime:
    def __init__(
        self,
        cfg: AssistantConfig,
        planner: PlannerPort,
        reader: ReaderPort,
        workspace: Workspace,
        journal: Journal,
        *,
        stops: Callable[[str], Awaitable[frozenset[str]]],
        routes: RoutePort,
        mutes: Mutes | None = None,
        shared: Shared | None = None,
        sensitive: Callable[[str], Awaitable[bool]] | None = None,
        workflows: WorkflowPort | None = None,
        platform: PlatformPort | None = None,
        drafts: DraftPort | None = None,
        history: HistoryPort | None = None,
        capability: CapabilityPort | None = None,
        memory_policy: MemoryPolicy | None = None,
        leaver_policy: LeaverPolicy | None = None,
        audit: AuditLog | None = None,
        erasure: ErasureLines | None = None,
        leave: Callable[[str], Awaitable[None]] | None = None,
        clock: Callable[[], float] = time.time,
        source_check: SourceCheckPort | None = None,
        usage: UsageCounter | None = None,
        company_planner: Callable[[DataClass], PlannerPort] | None = None,
    ) -> None:
        # The planner that knows what the company keeps, where it is switched on (ADR 0072).
        self.company_planner = company_planner
        # Sums of answered steps without the person for the administration (ADR 0056).
        self.usage = usage
        # Whether the person may still see the sources of a memory entry
        # (ASS-07, ADR 0046); without it a `quelle` entry is never used.
        self.source_check = source_check
        self._checks: dict[SourceKey, Check] = {}
        # Deletions asked for in the chat and of leavers go to the erasure
        # journal before they commit; assist-api writes the line (ADR 0048).
        self.erasure = erasure
        # Ends a leaver's sessions at the identity provider; the gate holds them.
        self.leave = leave
        # Expiry of memory entries and erasure of leavers (ASS-11, ADR 0042).
        self.memory_policy = memory_policy or MemoryPolicy()
        self.leaver_policy = leaver_policy or LeaverPolicy()
        self.audit, self.clock = audit, clock
        # The person's own conversation for the model call (ASS-04, ADR 0040).
        self.history = history if cfg.person else None
        # Whether the models behind the aliases can do what is declared (ASS-36-A3).
        self.capability = capability
        # Private app drafts behind a card; open cards live in this process (ADR 0036).
        self.drafts = drafts
        self.pending_drafts = PendingDrafts()
        # Cards of remembering wait in this process, one per room (ADR 0049).
        self.pending_cards = PendingCards()
        # Cards of writing tools wait in this process too, one per room (ADR 0055).
        self.pending_writes = PendingWrites()
        # Starting workflows of papaia Flow for the person (ADR 0029).
        self.workflows = workflows
        # Tool servers of the platform, released for the person (ADR 0032).
        self.platform = platform
        self.mutes = mutes or MemoryMutes()
        # Without a person there is nothing to share with the pages.
        self.shared = shared if cfg.person else None
        # Second check of the block list (ADR 0010); without it nothing is stored.
        self.sensitive = sensitive
        self.cfg, self.planner, self.reader, self.ws = cfg, planner, reader, workspace
        self.journal, self.stops = journal, stops
        # The class of each model route from the platform catalog, read once
        # per turn: a lowered class holds from the next turn (ASS-36-A1).
        self.routes = routes
        self.disclosed: set[str] = set()
        self.name = cfg.name

    async def silenced(self) -> bool:
        """Asked before every send: a stop set during a long turn still holds."""
        return bool(await self.stops("chat.reply"))

    def _profile(
        self, room: str, members: tuple[str, ...], *, direct: bool, routes: RouteCeilings
    ) -> Profile:
        cls = self.cfg.direct_class if direct else self.cfg.group_class
        ms = tuple(
            Member(m, self.cfg.roles.get(m, frozenset()), linked=m in self.cfg.roles)
            for m in members
        )
        # The member list was read by the provider with this event: age 0.
        room_p = room_profile(Room(room, ms, cls, 0, third_party_channel=False), self.cfg.mandate)
        # Effective ceiling: the lowest of room, operator and the planner alias's
        # class in the platform catalog (ASS-36-A1). A closed route lets nothing
        # above public through; the turn is refused before any model call.
        model = min(self.cfg.model_class, routes.planner.ceiling or DataClass.PUBLIC)
        return for_model(room_p, model)

    def _profiles(
        self,
        e: ChannelEvent,
        members: tuple[str, ...],
        own_dm: str | None,
        routes: RouteCeilings,
    ) -> dict[str, Profile]:
        profiles = {e.room: self._profile(e.room, members, direct=e.direct, routes=routes)}
        if own_dm is not None:
            pair = tuple(sorted({self.cfg.principal, self.cfg.own_id}))
            profiles[own_dm] = self._profile(own_dm, pair, direct=True, routes=routes)
        return profiles

    async def turn(
        self,
        e: ChannelEvent,
        members: tuple[str, ...],
        dm: DirectRoom | None,
        *,
        room_memory: tuple[str, ...] = (),
    ) -> TurnResult:
        # The provider's word is checked against the member lists it sent along:
        # a room counts as direct only with exactly the sender and the assistant.
        e = replace(e, direct=e.direct and set(members) == {e.sender_id, self.cfg.own_id})
        if self.shared is not None and await self.shared.deactivated(self.cfg.person) is not None:
            # A deactivated account: nothing of the person is used or sent (ASS-11-A3).
            self.journal("turn.person_deactivated", {})
            return TurnResult()
        pair = {self.cfg.principal, self.cfg.own_id}
        own_dm = None
        if dm is not None and e.sender_id == self.cfg.principal:
            if set(dm.members) == pair and dm.room != e.room:
                own_dm = dm.room
            elif not e.direct:
                self.journal("turn.direct_room_refused", {})
        # The person's state is loaded only for the person's own messages: the
        # turn refuses others anyway, and their turns must never carry it.
        own = self.shared if e.sender_id == self.cfg.principal else None
        # The name is no secret: others address the assistant by it too.
        stored = await self.shared.settings(self.cfg.person) if self.shared else None
        name = str((stored or {}).get("assistant_name") or self.cfg.name)
        if name != self.name:
            # A new name is introduced again in every room (FA-03, FA-05).
            self.name, self.disclosed = name, set()
        # With memory switched off no entry is used; they stay visible (ASS-11-A2).
        memory_on = LearningMode((stored or {}).get("learning_mode", "ask")) is not LearningMode.OFF
        entries = await own.memory(self.cfg.person) if own and memory_on else []
        # A ceiling lowered since the entry was stored holds before the next run.
        now = self.clock()
        entries = [(i, m) for i, m in entries if not self.memory_policy.due(m, now=now)]
        # Personal entries only in the direct room, never in a group room (FA-54);
        # a source entry only while its source is visible to the person (ASS-07).
        memory = await self._effective(entries, room=e.room, group=not e.direct, now=now)
        memory_ids = [i for i, _ in memory]
        # The routes are read once per turn, before the profiles that use them.
        routes = self.routes.current()
        profiles = self._profiles(e, members, own_dm, routes)
        # Only for the person's own messages: nobody else reaches their tools.
        mine = e.sender_id == self.cfg.principal
        remote = await self.platform.offered() if self.platform and mine else []
        # The earlier lines only of the person's own direct conversation: never a
        # group room's (ASS-04-A2), never for someone else's message (ASS-02-A2).
        earlier = (
            await self.history.before(self.cfg.person, e.room, e.message_id)
            if self.history is not None and mine and e.direct
            else []
        )
        cap = self.capability
        unfit = cap is not None and (await cap.current()).state == "unfit"
        ctx = TurnContext(
            assistant=self.cfg.assistant,
            name=name,
            principal=self.cfg.principal,
            lang=self.cfg.lang,
            addressing=Addressing(self.cfg.own_id, (name,)),
            profiles=profiles,
            dm_room=e.room if e.direct else own_dm,
            disclosed=frozenset(self.disclosed),
            muted=await self.mutes.muted(self.cfg.assistant, e.instance, e.room),
            stopped=await self.stops("chat.reply"),
            stop_check=self.stops,
            trust_level=self.cfg.trust_level,
            levels=((stored or {}).get("levels") if own else None) or self.cfg.levels,
            ceilings=self.cfg.ceilings,
            limits=self.cfg.limits,
            # Entries of a group room of the window, for its members now (ADR 0058);
            # the event carries none for a direct conversation.
            memory=tuple(m.content for _, m in memory)
            + (room_memory if mine and not e.direct else ()),
            history=tuple((h.role, h.text) for h in window(earlier, self.cfg.history_max_lines)),
            model_unfit=unfit,
            routes_closed=tuple(r.alias for r in routes.closed()),
            reader_ceiling=min(self.cfg.model_class, routes.reader.ceiling or DataClass.PUBLIC),
            mandate_tools={
                **{n: t.hash for n, t in TOOLS.items() if n in self.cfg.tools},
                **{t.name: t.pin for t in remote},
            },
        )
        # The room as the channel reported it with the event (ADR 0036).
        room = room_of(
            e.direct,
            members,
            principal=self.cfg.principal,
            own=self.cfg.own_id,
            persons=self.cfg.persons,
        )
        platform = self.platform
        # One correlation id per question, made here once and carried by every
        # call of the gate in this turn, never one per call (ASS-22-A13).
        call, prepare, question, checks = self._gate_calls(e, room)

        # Sources the recent turns of the room showed: a reminder's text written
        # after them is labelled with them, like a memory entry (ISB-B06, ASS-17-A5).
        recent: list[SourceRef] = (
            await own.recent_sources(
                self.cfg.person,
                e.room,
                turns=max(self.cfg.history_max_lines, SOURCE_TURNS_MIN),
            )
            if own is not None and e.direct and e.instance == WEB_CHANNEL
            else []
        )
        gate = LocalGate(
            ctx,
            self.ws,
            record=self._record if self.shared else None,
            platform=Platform(remote, call, prepare) if platform and remote else None,
        )
        ports = TurnPorts(
            self.planner,
            self.reader,
            gate,
            self.journal,
            memory=self if self.shared else None,
            workflows=self.workflows,
            drafts=self.drafts if mine else None,
            pending_drafts=self.pending_drafts,
            capture=self._capture(gate, memory) if own is not None and e.direct else None,
            company_planner=self.company_planner,
            writes=self._writes() if platform is not None and mine else None,
            # Wishes for a group room of the window, only for its member's own
            # question there (ADR 0058); assist-api checks membership again.
            room_acts=RoomActs(lambda: gate.sources)
            if mine and not e.direct and room_of_channel(e.room)
            else None,
            # Wishes about the person's reminders, only in her own window: only
            # the window draws the card, and assist-api checks the person again (ADR 0062).
            reminder_acts=ReminderActs(self.cfg.lang, lambda: [*recent, *gate.sources])
            if mine and e.direct and e.instance == WEB_CHANNEL
            else None,
        )
        result = await handle_message(e, ctx, ports)
        self._room_audit(room, question, checks)
        if result.route_closed:
            self._route_audit(routes, profiles[e.room])
        if own is not None and result.outgoing:
            await usage_count(self.usage, self.clock(), CONVERSATIONS, "", self.cfg.person)
        if own is not None and result.memory_used and memory_ids:
            # One line per entry sent to the model, in the person's log (ASS-10-A3).
            cid = new_correlation_id()
            await own.log_memory(
                self.cfg.person,
                [
                    memory_log.by_service(
                        memory_log.USED,
                        person=self.cfg.person,
                        service=SERVICE,
                        correlation_id=cid,
                        at=now,
                        entry=str(i),
                    )
                    for i in memory_ids
                ],
            )
        if own is not None:
            # Ids of what this turn showed: the label of a later entry follows them.
            await own.mark_sources(self.cfg.person, e.room, tuple(gate.sources))
        self.disclosed |= result.disclosed
        if result.mute is not None:
            await self.mutes.set(self.cfg.assistant, e.instance, e.room, on=result.mute)
        return result

    def _gate_calls(
        self, e: ChannelEvent, room: RoomContext
    ) -> tuple[Call, Call, Question, RoomChecks]:
        """Reads and cards of the turn through the gate, all in one question.

        The question's correlation id is made here, once per turn; every read
        carries it with the room, and what the gate reports of a group room's
        rights checks is counted for the question's audit row (ASS-22-A13).
        """
        platform = self.platform
        question = Question.new(room_key(e.instance, e.room))
        checks = RoomChecks()

        async def call(tool: PlatformTool, args: dict[str, Any]) -> Mapping[str, Any]:
            assert platform is not None  # noqa: S101 - only passed with a platform
            out = await platform.call(tool, args, room, question=question)
            checks.add(out)
            return out

        async def prepare(tool: PlatformTool, args: dict[str, Any]) -> Mapping[str, Any]:
            assert platform is not None  # noqa: S101 - only passed with a platform
            return await platform.prepare(tool, args)

        return call, prepare, question, checks

    def _route_audit(self, routes: RouteCeilings, room: Profile) -> None:
        """One row per closed route of a refused turn: alias and classes, never content."""
        if self.audit is None:
            return
        own = room.data_class_ceiling if room.room_ceiling is None else room.room_ceiling
        cid = new_correlation_id()
        for r in routes.closed():
            self.audit.model_route_closed(
                sub=self.cfg.person or None,
                correlation_id=cid,
                alias=r.alias,
                catalog_class=r.catalog,
                env_class=r.env,
                room_class=own.name.lower(),
                reason=r.reason,
            )

    def _room_audit(self, room: RoomContext, question: Question, checks: RoomChecks) -> None:
        """One row per group-room question whose reads ran the rights check (ASS-22-A13)."""
        if self.audit is not None and room.kind == "group" and self.cfg.person:
            checks.audit(self.audit, sub=self.cfg.person, question=question)

    def _capture(self, gate: LocalGate, used: list[tuple[int, MemoryEntry]]) -> Capture:
        """Remembering behind a card for this turn of the person (ADR 0049)."""
        assert self.shared is not None  # noqa: S101 - only built with shared state
        shared, person = self.shared, self.cfg.person
        turns = max(self.cfg.history_max_lines, SOURCE_TURNS_MIN)

        async def sources(room: str) -> list[SourceRef]:
            # What the recent turns of the room and this turn showed: the label
            # follows them, never the model (ADR 0042).
            recent = await shared.recent_sources(person, room, turns=turns)
            return list(dict.fromkeys([*recent, *gate.sources]))

        async def erase(entry_id: int) -> None:
            assert self.erasure is not None  # noqa: S101 - only passed with a journal
            await self.erasure.memory(person, entry_id, reason=PERSON_REQUEST)

        return Capture(
            shared,
            person,
            self.cfg.lang,
            self.pending_cards,
            self.journal,
            self.clock,
            sources,
            self.sensitive,
            others=tuple(self._others()),
            policy=self.memory_policy,
            audit=self.audit,
            suggestions=self.cfg.memory_suggestions,
            used=tuple(used),
            erase=erase if self.erasure is not None else None,
        )

    def _writes(self) -> WriteCards:
        """Writing tools behind a card for this turn of the person (ADR 0055)."""
        platform = self.platform
        assert platform is not None  # noqa: S101 - only built with a platform
        return WriteCards(
            self.pending_writes,
            platform.confirm,
            self.cfg.lang,
            self.journal,
            self.clock,
            name=self.cfg.principal.lstrip("@").split(":")[0],
        )

    def _others(self) -> list[str]:
        """The names of the other linked persons: nothing is remembered about them."""
        return [
            m.lstrip("@").split(":")[0]
            for m in self.cfg.roles
            if m not in (self.cfg.principal, self.cfg.own_id)
        ]

    async def _record(self, kind: str, facts: dict[str, str]) -> None:
        assert self.shared is not None  # noqa: S101 - only passed with shared state
        if kind == READ:
            facts = {**facts, "day": time.strftime("%Y-%m-%d", time.gmtime())}
        await self.shared.record(self.cfg.person, kind, facts)

    async def retention(self) -> dict[str, int]:
        """The run of ASS-11: due entries go with reason "expiry"; a leaver after the period."""
        if self.shared is None:
            return {}
        now, person = self.clock(), self.cfg.person
        left = await self.shared.deactivated(person)
        if left is not None:
            if not self.leaver_policy.erase_due(left, now=now):
                return {}
            if self.leave is not None:
                try:
                    await self.leave(person)
                except PermissionError as exc:
                    # Once the rows are gone nobody can end them: the next run tries again,
                    # for a week. Then the sessions are left to run out by themselves.
                    held = not self.leaver_policy.erase_due(left, now=now - LEAVE_TRIES_S)
                    self.journal(
                        "retention.held" if held else "retention.sessions_left",
                        {
                            "code": str(getattr(exc, "code", "")),
                            # Why: no answer, or what the provider said (`invalid_client`).
                            "reason": str(getattr(exc, "detail", "")),
                        },
                    )
                    if held:
                        return {}
            if self.erasure is not None:
                await self.erasure.memory_all(person, reason=LEAVER)
                await self.erasure.reminders_all(person, reason=LEAVER)
            # Channel principal and assistant come from the operator's record.
            counts = await self.shared.erase_person(
                person, now=now, after_days=self.leaver_policy.delete_after_days
            )
            if counts is None:
                # Erased by an earlier run: nothing to prove twice.
                return {}
            self._audit_delete(
                "person_erase", sorted(k for k, n in counts.items() if n), sum(counts.values())
            )
            self.journal("retention.erased", dict(counts))
            return counts
        n = await self.shared.expire_memory(person, now=now, max_days=self.memory_policy.max_days)
        if n:
            self._audit_delete("memory_expire", ["memory_entries"], n)
        self.journal("retention.expired", {"deleted": n})
        return {"memory_entries": n} if n else {}

    async def _effective(
        self, entries: list[tuple[int, MemoryEntry]], *, room: str, group: bool, now: float
    ) -> list[tuple[int, MemoryEntry]]:
        """The entries of this step; sources are checked first, a revoked one blocks its entry."""
        if not group:
            await self._check_sources([m for _, m in entries], now=now)
            gone = revoked(entries, self._checks, now=now)
            if gone:
                await self._block(gone)
                entries = [(i, m) for i, m in entries if i not in set(gone)]
        return effective_entries(
            entries,
            room=room,
            room_is_group=group,
            checks=self._checks,
            now=now,
            limit=self.cfg.memory_per_step,
        )

    async def _check_sources(self, entries: list[MemoryEntry], *, now: float) -> None:
        """Ask the servers about every source without an answer of the last 60 s (KE-12)."""
        self._checks = {k: c for k, c in self._checks.items() if 0 <= now - c.at <= CHECK_MAX_AGE_S}
        refs = to_check(entries, self._checks, now=now)
        if not refs or self.source_check is None:
            return
        by_server: dict[str, list[SourceKey]] = {}
        for ref in refs:
            by_server.setdefault(ref.catalog_id, []).append(key_of(ref))
        for server, keys in by_server.items():
            for start in range(0, len(keys), CHECK_BATCH):
                batch = keys[start : start + CHECK_BATCH]
                try:
                    found = await self.source_check.check(server, [(k[1], k[2]) for k in batch])
                except (ToolError, PermissionError) as exc:
                    # Not confirmed: the entries stay out of this step, not blocked.
                    code = str(getattr(exc, "code", "")) or "ASSIST-TOOLS-REFUSED"
                    self.journal("memory.check_failed", {"server": server, "code": code})
                    continue
                if len(found) != len(batch):
                    self.journal(
                        "memory.check_failed", {"server": server, "code": "ASSIST-TOOLS-PROTOCOL"}
                    )
                    continue
                for key, allowed in zip(batch, found, strict=True):
                    self._checks[key] = Check(allowed is True, now)

    async def _block(self, ids: list[int]) -> None:
        """Block the entries whose source the person may no longer see: one audit row."""
        assert self.shared is not None  # noqa: S101 - entries come from shared state only
        n = 0
        for eid in ids:
            n += await self.shared.block_memory(self.cfg.person, eid)
        if n and self.audit is not None:
            self.audit.service_operation(
                account="assist-core",
                correlation_id=str(uuid.uuid4()),
                operation="memory_block",
                effect="write",
                person=self.cfg.person,
                objects=["memory_entries"],
                count=n,
            )
        self.journal("memory.blocked", {"count": n})

    def _audit_delete(self, operation: str, objects: list[str], count: int) -> None:
        if self.audit is not None and count:
            self.audit.service_operation(
                account="assist-core",
                correlation_id=str(uuid.uuid4()),
                operation=operation,
                effect="delete",
                person=self.cfg.person,
                objects=objects,
                count=count,
            )

    async def forget(self, room: str) -> bool:
        assert self.shared is not None  # noqa: S101 - only offered with shared state
        mine = [
            (i, m) for i, m in await self.shared.memory(self.cfg.person) if m.origin_room == room
        ]
        if not mine:
            return False
        newest = max(i for i, _ in mine)
        if self.erasure is not None:
            await self.erasure.memory(self.cfg.person, newest, reason=PERSON_REQUEST)
        deleted = memory_log.by_service(
            memory_log.DELETED,
            person=self.cfg.person,
            service=SERVICE,
            correlation_id=new_correlation_id(),
            at=self.clock(),
            entry=str(newest),
        )
        await self.shared.forget(self.cfg.person, newest, deleted)
        return True
