"""State of one installation, held by assist-api.

In M1 the state lives in memory behind this class; the tables in
`app/db/migrations` mirror it and the database-backed store replaces it in M2.
A fresh installation follows SE-53: no assistant, no channel, mail access off,
groups only when addressed, ceilings per SE-21.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from ipaddress import IPv4Network, IPv6Network
from typing import Any

from app.auth.audit import AuditLog
from app.auth.grants import GrantRegistry
from app.auth.sealed import SealedStore
from app.channels.web import CoreInlet, MemoryWebChat, WebChat
from app.connectors.connect import PersonConnections
from app.core import personal_settings as ps
from app.core.assistants import AssistantSpec
from app.core.channel_test import ChannelTests, MemoryChannelTests
from app.core.delivery import Delivery, MemoryAddresses
from app.core.governance import Chain
from app.core.halt import SCOPE as HALT_SCOPE
from app.core.halt import HaltGuard
from app.core.levels import (
    ACTION_TYPES,
    Ceilings,
    LevelError,
    Limits,
    cap,
    default_ceilings,
    validate_setting,
)
from app.core.memory import LearningMode, by_hand, by_hand_entry
from app.core.memory_log import Note
from app.core.memory_store import MemoryStore
from app.core.names import DEFAULT_NAME, AssistantNameError, check_name
from app.core.now import real
from app.core.occasions import CHECK_S
from app.core.persons import MemoryPersons, Persons
from app.core.profiles import START_PROFILES, apply_profile
from app.core.reminders import KEEP_DAYS, MAX_ACTIVE, MemoryReminders, ReminderStore
from app.core.retention import LeaverPolicy
from app.core.shared import Shared
from app.core.stops import StopRegistry, StopTarget
from app.core.transparency import ActionJournal, SourceReads
from app.core.usage import MemoryUsage, UsageCounter
from app.peers.exchange import ExchangeLog

# Allowed values per personal setting (FA-77). `None` means free text.
SETTING_VALUES: dict[str, tuple[object, ...] | None] = {
    "tone": ("neutral", "brief", "friendly"),
    "learning_mode": ("off", "ask", "silent"),
    "proactivity": ("on_request", "daily_digest", "notify"),
    "attentive_mode": (True, False),
    "group_mode": ("addressed_only", "attentive"),
    "approval_path": ("page", "chat"),
    "disclose_to_assistants": ("none", "free_busy", "details"),
    "assistant_name": None,  # checked by app.core.naming
}


def same(value: object, allowed: tuple[object, ...] | list[object]) -> bool:
    """`1 == True` in Python; a choice matches only a value of its own type."""
    return any(type(a) is type(value) and a == value for a in allowed)


class SettingsError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class Registered:
    id: str
    spec: AssistantSpec
    changes: int = 1
    incidents: int = 0


@dataclass
class Installation:
    ceilings: Ceilings = field(default_factory=default_ceilings)
    limits: Limits = field(default_factory=lambda: Limits(flow=False, model_fit=False))
    channels: list[str] = field(default_factory=list)
    mail_access: bool = False
    group_mode: str = "addressed_only"
    chain: Chain = field(default_factory=Chain)
    assistants: dict[str, Registered] = field(default_factory=dict)
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    idempotency: dict[tuple[str, str], tuple[str, int, Any]] = field(default_factory=dict)
    spans: list[dict[str, Any]] = field(default_factory=list)
    stops: StopRegistry = field(init=False)
    grants: GrantRegistry = field(init=False)
    memory: MemoryStore = field(default_factory=MemoryStore)
    exchanges: ExchangeLog = field(default_factory=ExchangeLog)
    reads: SourceReads = field(init=False)
    actions: ActionJournal = field(init=False)
    # State shared with assist-core in assist-db (ADR 0019); None: this process only.
    shared: Shared | None = None
    # Names of the persons of the installation: no assistant may carry one.
    person_names: tuple[str, ...] = ()
    # Chat window of the web workplace (ADR 0020): the conversation, the way to
    # assist-core and the secret both sides sign with.
    chat: WebChat = field(default_factory=MemoryWebChat)
    core: CoreInlet | None = None
    channel_secret: str = ""
    assistant_account: str = "fido"
    # The platform's connection registry, called with the person's session (ADR 0020).
    connections: PersonConnections | None = None
    # The person's grant for the registry through assist-gate (ADR 0027).
    registry_grant: Any = None
    # The grant page of the holder assist-gate (ADR 0040): app.api.delegation_flow.DelegationFlow
    delegation: Any = None
    # Approvals by a tap (CIBA, ADR 0027): app.api.approvals.Approvals
    approvals: Any = None
    # The platform catalog for the frame's switcher and the rows into other
    # modules (ADR 0045): app.shell.PlatformCatalog; None shows the module alone.
    platform: Any = None
    # assist-gate for the page "Workflows" (ADR 0029): flow_list, flow_release.
    workflow_gate: Any = None
    # assist-gate for the tool servers of the platform (ADR 0032): tool_*.
    tool_gate: Any = None
    # Group rooms of the chat window (ADR 0054): app.core.group_rooms.GroupRooms;
    # None: the installation offers no rooms.
    rooms: Any = None
    # The core's people lookup through assist-gate (RE-51): `people_lookup(person, query)`,
    # the gate client's (app.services.gate_rooms.PeopleCalls).
    people: Any = None
    # Room memory and room reminders (ADR 0058): app.core.room_memory.RoomMemory and
    # app.core.room_reminders.RoomReminders over the same rooms; None: not offered.
    room_memory: Any = None
    room_reminders: Any = None
    # Set by the room routes: keeps or recomputes an answer of the core for a room.
    room_answer: Any = None
    # The core's summary for "What did I miss?" (ADR 0057): async (lines, lang) ->
    # the model's statements; None: the room offers no catching up.
    catch_up: Any = None
    # Set by the room routes: carries out a wish of the core for a room (ADR 0058).
    room_act: Any = None
    # Brand of the frame without a catalog branding: app.shell.Branding (ADR 0045).
    branding: Any = None
    # Notifications of Flow for the chat window (ADR 0034): the shared secret
    # (empty: nothing is taken), the origin of Flow's console for links, and
    # the stops kept in assist-db next to those of this process.
    flow_notice_secret: bytes = b""
    flow_console: str = ""
    # Notices of Studio for the chat window (ADR 0069): Studio's own key
    # (empty: nothing is taken) and the origin of its console for links.
    studio_notice_secret: bytes = b""
    studio_console: str = ""
    # Persons of the identity provider a notice named before they ever opened
    # the assistant (ASS-03): the id only, app.db.persons.DbPersons in assist-db.
    persons: Persons = field(default_factory=MemoryPersons)
    stored_stops: Any = None
    # Where REST sets and lifts stops, so assist-core and assist-gate see them
    # (F-ASS-29): app.db.stops.DbStopRegistry (async set/lift); None: this
    # process only.
    stop_store: Any = None
    # The platform-wide emergency halt of the core (PLT-61), the kit's guard:
    # None without the state folder (`PAPAIA_HALT_DIR`).
    halt: HaltGuard | None = None
    # Personal settings area of the platform (ADR 0035): the address the
    # settings page links to (empty: no link), and the export of all data of
    # one person from assist-db: async (person) -> {"person", "tables"}.
    me_url: str = ""
    exporter: Any = None
    # Days from the mark of a person who left to the erasure of their data
    # (`ASSIST_LEAVER_DELETE_DAYS`, the setting of assist-core's run). The
    # summary of the area names no period: no run erases by itself (ADR 0042).
    leaver_policy: LeaverPolicy = field(default_factory=LeaverPolicy)
    # Entries of the settings page that wait for a new sign-in of their
    # person: person -> (until, entries). Only in this process (ADR 0035).
    pending_forms: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)
    # `papaia.audit/1` rows of this service: sign-in decisions and every
    # deletion a person makes of her own data (ADR 0040), and the settings of
    # the frame (ADR 0045).
    audit: AuditLog = field(default_factory=AuditLog)
    # The module's erasure journal (ADR 0048): app.ops.erasure.Eraser; None
    # while `ASSIST_ERASURE_*` is not set.
    erasure: Any = None
    # Reminders by time (ADR 0041): the store, the limit of active reminders per
    # person, the zone the time reader uses, the secret of the due service
    # (empty: `/internal/due` does not exist) and the clock.
    reminders: ReminderStore = field(default_factory=MemoryReminders)
    reminders_max_active: int = MAX_ACTIVE
    # Repeating reminders on or off (ASS-20), and how many days done and
    # cancelled reminders are kept before they are deleted (ASS-18-A3).
    reminders_recurring: bool = True
    reminders_keep_days: int = KEEP_DAYS
    zone: str = "Europe/Berlin"
    due_secret: bytes = b""
    # The network of the due service (`ASSIST_DUE_SOURCES`); empty: any
    # address that did not come through the proxy (F-ASS-14, W-15).
    due_sources: tuple[IPv4Network | IPv6Network, ...] = ()
    # Reminders on an occasion in the archive (ADR 0047): the gate client that
    # asks the archive with the person's delegation, the catalog id of the
    # archive's tool server (empty: no such reminders) and the interval of checks.
    occasion_gate: Any = None
    occasion_archive: str = ""
    occasion_check_s: int = CHECK_S
    # Usage figures without persons (ADR 0056): app.db.usage.DbUsage in assist-db.
    usage: UsageCounter = field(default_factory=MemoryUsage)
    clock: Callable[[], datetime] = real
    # Delivery by the person's preference (F-ASS-15, ADR 0053): preference
    # source, mail relay and sender, the check of linked sources. The
    # verified addresses of persons who signed in to this process; the mail
    # channel is used only for them.
    delivery: Delivery = field(default_factory=Delivery)
    addresses: MemoryAddresses = field(default_factory=lambda: MemoryAddresses({}))
    # The test message of My area for the chat window (F-ASS-15, MF-12): the
    # name the card gives (`ASSIST_INSTALLATION_NAME`) and the count per person,
    # in assist-db (app.db.channel_tests.DbChannelTests) so a restart keeps it.
    installation_name: str = "papAIa"
    channel_tests: ChannelTests = field(default_factory=MemoryChannelTests)

    def __post_init__(self) -> None:
        self.stops = StopRegistry(self.chain)
        self.grants = GrantRegistry(SealedStore.with_new_master_key(), self.chain)
        self.reads = SourceReads(self.chain)
        self.actions = ActionJournal(self.chain)

    async def held(self, target: StopTarget) -> frozenset[str]:
        """The scopes that hold `target`: the platform halt, this process's and the stored stops.

        Stops that cannot be read count as a stop of the installation.
        """
        found = set(self.stops.active_for(target))
        if self.halt is not None and self.halt.halted():
            found.add(HALT_SCOPE)
        if self.stored_stops is not None:
            try:
                found |= set(await self.stored_stops(target))
            except Exception:  # noqa: BLE001 - stops that cannot be read count as a stop
                found.add("installation")
        return frozenset(found)

    def register(self, spec: AssistantSpec, *, by: str) -> Registered:
        reg = Registered(uuid.uuid4().hex, spec)
        self.assistants[reg.id] = reg
        self.chain.append(
            "assistant.created", actor=by, subject=reg.id, facts={"principal": spec.principal}
        )
        return reg

    def default_levels(self) -> dict[str, int]:
        return {n: cap(a, self.ceilings, self.limits) for n, a in ACTION_TYPES.items()}

    def offered(self) -> dict[str, list[object]]:
        """Values this installation offers where it narrows (DS-07)."""
        return ps.option_values(ps.runtime("channels", self.ceilings, self.limits, self.group_mode))

    def validate_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        """The change in its checked form, or `SettingsError` (FA-77, DS-07).

        Every way of changing settings goes through here: REST, the page, the
        contract of the personal settings area and the start profiles.
        """
        body = dict(body)
        levels = body.pop("levels", {})
        if not isinstance(levels, dict):
            raise SettingsError("ASSIST-API-INVALID")
        offered = self.offered()
        for key, value in body.items():
            allowed = SETTING_VALUES.get(key, ())
            if key not in SETTING_VALUES or (allowed is not None and not same(value, allowed)):
                raise SettingsError("ASSIST-API-INVALID")
            if key in offered and not same(value, offered[key]):
                raise SettingsError("ASSIST-SETTINGS-NOT-OFFERED")
        if "assistant_name" in body:
            try:
                body["assistant_name"] = check_name(
                    str(body["assistant_name"]), others=self.person_names
                )
            except AssistantNameError as exc:
                raise SettingsError(exc.code) from exc
        for name, level in levels.items():
            action = ACTION_TYPES.get(name)
            if action is None or not isinstance(level, int) or isinstance(level, bool):
                raise SettingsError("ASSIST-API-INVALID")
            try:
                validate_setting(action, level, self.ceilings, self.limits)
            except LevelError as exc:
                raise SettingsError(exc.code) from exc
        return {**body, "levels": dict(levels)}

    def change_settings(self, person: str, body: dict[str, Any]) -> dict[str, Any]:
        """Validate everything first, then apply at once and journal (FA-77)."""
        body = self.validate_settings(body)
        levels = body.pop("levels")
        current = self.settings_for(person)
        current.update(body)
        current["levels"].update(levels)
        keys = ",".join(sorted([*body, *(f"level:{n}" for n in levels)]))
        self.chain.append(
            "settings.changed", actor=person, subject=person, facts={"keys": keys[:200]}
        )
        return current

    def profile_settings(self, profile: str) -> dict[str, Any]:
        """A start profile within what the organisation released (DS-07).

        Where the installation narrows, the profile takes the first offered
        value: without the release, the attentive mode stays off.
        """
        if profile not in START_PROFILES:
            raise SettingsError("ASSIST-API-INVALID")
        body = apply_profile(profile)
        for key, options in self.offered().items():
            if key in body and not same(body[key], options):
                body[key] = options[0]
        return body

    def apply_start_profile(self, person: str, profile: str) -> dict[str, Any]:
        body = self.profile_settings(profile)
        current = self.settings_for(person)
        current.update(body)
        self.chain.append(
            "settings.profile", actor=person, subject=person, facts={"profile": profile}
        )
        return current

    def widens(self, person: str, body: dict[str, Any]) -> bool:
        """Whether a change allows more in a group the guarantee set marks."""
        current = self.settings_for(person)
        after = {**current, **body, "levels": {**current["levels"], **body.get("levels", {})}}
        return ps.widens(ps.sensitive_values(current), ps.sensitive_values(after))

    def settings_etag(self, person: str) -> str:
        """Version of all settings of the person, for `If-Match` and the page."""
        return ps.etag("*", ps.all_values(self.settings_for(person)))

    def settings_for(self, person: str) -> dict[str, Any]:
        if person not in self.settings:
            self.settings[person] = {
                **apply_profile("reserved"),
                "assistant_name": DEFAULT_NAME,
                "levels": self.default_levels(),
            }
        return self.settings[person]

    async def load_settings(self, person: str) -> dict[str, Any]:
        """The stored settings win over this process: assist-core reads the same."""
        current = self.settings_for(person)
        if self.shared is not None:
            stored = await self.shared.settings(person)
            if stored is not None:
                levels = {**current["levels"], **stored.get("levels", {})}
                current.update(stored)
                current["levels"] = levels
        return current

    async def store_settings(self, person: str) -> None:
        if self.shared is not None:
            await self.shared.save_settings(person, self.settings_for(person))

    async def write_memory(
        self, person: str, text: str, *, origin_room: str, written: Note | None = None
    ) -> tuple[str, int | None]:
        """An entry the person writes herself (F-ASS-09, ME-48): no model, the checks of all.

        The chat window's form and the personal area both store here, in the
        memory the turns of assist-core read. The code of the outcome and the
        id of the stored entry, or None when nothing was stored. With assist-db
        `written` goes into the person's log and the audit outbox in the
        transaction of the entry (ADR 0051).
        """
        settings = await self.load_settings(person)
        try:
            mode = LearningMode(settings.get("learning_mode", "ask"))
        except ValueError:
            mode = LearningMode.OFF  # an unknown mode stores nothing
        out = by_hand(
            text,
            owner=person,
            mode=mode,
            at=int(self.clock().timestamp()),
            origin_room=origin_room,
            policy=self.memory.policy,
        )
        if out.entry is None:
            return out.code, None
        if self.shared is not None:
            return out.code, await self.shared.note(out.entry, written)
        return out.code, self.memory.add(by_hand_entry(out.entry))
