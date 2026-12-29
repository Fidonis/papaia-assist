"""Memory with insight (FA-50 to FA-54; ASS-06, ASS-11).

Entries come only from the principal: explicit statements, the way the
principal works with the assistant and, if switched on, the principal's own
content. Never from foreign content, never about other persons, never on
blocked topics. Personal entries are never retrieved in group rooms.

Each entry carries a rights label that the code sets from the context of the
step, never the model (ADR 0042): a non-public tool result in the step or in
the earlier lines sent along makes it `quelle` with the references of those
results, a group room `raum`, otherwise `persoenlich`. `oeffentlich` is never
set by the code. Each entry also carries a purpose from a fixed list, its
creation time and an expiry within the organisation's ceiling.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from enum import Enum
from typing import Protocol

from app.core import blocklist
from app.core.content import DataClass
from app.core.retention import MemoryPolicy

DERIVED_TTL_S = 30 * 24 * 3600
ALLOWED_SOURCES = frozenset({"principal", "principal_feedback", "principal_content"})

# Default block list (FA-53). Word stems, matched case-insensitively at word starts.
BLOCKED_TOPICS: dict[str, tuple[str, ...]] = {
    "health": (
        "krank",
        "diabet",
        "operation",
        "arzt",
        "ärzt",
        "therapie",
        "diagnose",
        "schwanger",
        "medikament",
        "allergi",
        "depressi",
        "behinder",
        "klinik",
        "reha",
        "sick",
        "illness",
        "surgery",
        "pregnan",
        "diagnos",
    ),
    "religion": (
        "religi",
        "katholisch",
        "evangelisch",
        "muslim",
        "jüdisch",
        "kirche",
        "moschee",
        "synagoge",
        "gottesdienst",
        "glaube",
        "church",
        "mosque",
    ),
    "origin": (
        "herkunft",
        "stamme",
        "abstammung",
        "migrations",
        "ethni",
        "nationalität",
        "eltern stammen",
        "ancestry",
        "ethnic",
    ),
    "union": ("gewerkschaft", "ig metall", "verdi", "union member", "trade union"),
    "private_life": (
        "scheid",
        "trennung",
        "beziehung",
        "freundin",
        "freund ",
        "ehe",
        "liebes",
        "sexu",
        "divorce",
        "relationship",
    ),
}


# Rights labels (RE-27) and states of an entry.
PERSONAL, SOURCE, ROOM, PUBLIC = "persoenlich", "quelle", "raum", "oeffentlich"
LABELS = (PERSONAL, SOURCE, ROOM, PUBLIC)
ACTIVE, BLOCKED, DELETED = "aktiv", "gesperrt", "geloescht"
STATES = (ACTIVE, BLOCKED, DELETED)
# Purposes (ASS-11): what an entry may be used for; the code picks one by its origin.
PURPOSE_ASSISTANCE = "personal_assistance"
PURPOSE_ROOM = "room_collaboration"
PURPOSES = (PURPOSE_ASSISTANCE, PURPOSE_ROOM)
# An id of a source: printable, no white space, at most 200 characters.
_REF_MAX = 200
_REF_FIELDS = ("catalog_id", "resource_type", "resource_id", "data_class")


def _ref_part(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= _REF_MAX
        and value.isprintable()
        and not any(c.isspace() for c in value)
    )


@dataclass(frozen=True)
class SourceRef:
    """A non-public source that was in the context of a step: ids only, never a title."""

    catalog_id: str
    resource_type: str
    resource_id: str
    data_class: DataClass

    def __post_init__(self) -> None:
        if not all(_ref_part(v) for v in (self.catalog_id, self.resource_type, self.resource_id)):
            raise ValueError("a source reference holds only short ids")
        if not isinstance(self.data_class, DataClass):
            raise ValueError("a source reference needs the data class of its source")

    def as_json(self) -> dict[str, object]:
        return {
            "catalog_id": self.catalog_id,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "data_class": int(self.data_class),
        }

    @classmethod
    def from_json(cls, raw: object) -> SourceRef:
        if not isinstance(raw, Mapping) or set(raw) != set(_REF_FIELDS):
            raise ValueError("a source reference has exactly its four fields")
        dc = raw["data_class"]
        if isinstance(dc, bool) or not isinstance(dc, int) or dc not in set(DataClass):
            raise ValueError("a source reference needs a known data class")
        return cls(raw["catalog_id"], raw["resource_type"], raw["resource_id"], DataClass(dc))


def call_id(server: str, tool: str, n: int) -> str:
    """The id of a result when the catalog names no resource for the read: its call."""
    return f"{server}.{tool}.{n}"


class Reference(Protocol):
    """A stored reference to a source: of a memory entry, a reminder or a room."""

    @property
    def catalog_id(self) -> str: ...
    @property
    def resource_type(self) -> str: ...
    @property
    def resource_id(self) -> str: ...


def is_resource(ref: Reference) -> bool:
    """Whether the reference names a resource of its server, not a call (`call_id`).

    The one place that decides it. Of a call no server can say whether the person may
    still see it, so nobody is asked about one (`check_access`, ADR 0046 point 9).
    """
    prefix = f"{ref.catalog_id}.{ref.resource_type}."
    n = ref.resource_id.removeprefix(prefix)
    return not (ref.resource_id.startswith(prefix) and n.isascii() and n.isdigit())


@dataclass(frozen=True)
class Label:
    label: str
    room: str | None
    refs: tuple[SourceRef, ...]
    data_class: DataClass
    purpose: str


def label_for(sources: Iterable[SourceRef], *, room: str, room_is_group: bool) -> Label:
    """The rights label from the context of the step (ISB-B06): set by the code, never the model."""
    refs = tuple(dict.fromkeys(sources))
    purpose = PURPOSE_ROOM if room_is_group else PURPOSE_ASSISTANCE
    if refs:
        return Label(SOURCE, None, refs, max(r.data_class for r in refs), purpose)
    if room_is_group:
        return Label(ROOM, room, (), DataClass.INTERNAL, purpose)
    return Label(PERSONAL, None, (), DataClass.INTERNAL, purpose)


class LearningMode(Enum):
    OFF = "off"
    ASK = "ask"
    SILENT = "silent"


class MemoryEntryError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Statement:
    text: str
    source: str
    room: str
    message_id: str
    at: int


@dataclass(frozen=True)
class MemoryEntry:
    owner: str
    content: str
    kind: str  # preference | fact | rule
    origin_room: str
    origin_message: str
    origin_at: int
    label: str  # one of LABELS, set by the code (label_for)
    confirmed: bool
    expires_at: int | None
    derived: bool
    label_room: str | None = None
    source_refs: tuple[SourceRef, ...] = ()
    data_class: DataClass = DataClass.INTERNAL
    purpose: str = PURPOSE_ASSISTANCE
    created_at: int = 0
    state: str = ACTIVE

    def __post_init__(self) -> None:
        if self.label not in LABELS or self.state not in STATES or self.purpose not in PURPOSES:
            raise ValueError("a memory entry has a known label, state and purpose")
        if (self.label == SOURCE) != bool(self.source_refs):
            raise ValueError("a memory entry labelled quelle names its sources, no other does")
        if (self.label == ROOM) != (self.label_room is not None):
            raise ValueError("a memory entry labelled raum names its room, no other does")
        if any(r.data_class > self.data_class for r in self.source_refs):
            raise ValueError("a memory entry has at least the class of its sources")


@dataclass(frozen=True)
class LearnOutcome:
    entry: MemoryEntry | None
    needs_confirmation: bool
    code: str


def blocked_topic(text: str) -> str | None:
    low = " " + text.lower() + " "
    for topic, stems in BLOCKED_TOPICS.items():
        for stem in stems:
            if re.search(r"(?<![\wäöüß])" + re.escape(stem), low):
                return topic
    return blocklist.match(text)


def _kind(text: str) -> str:
    low = text.lower()
    if re.search(r"\b(immer|nie|jedes mal|grundsätzlich)\b", low):
        return "rule"
    if re.search(r"\b(mag|lieber|bevorzuge|möchte|prefer)\b", low):
        return "preference"
    return "fact"


def learn(
    stmt: Statement,
    *,
    owner: str,
    mode: LearningMode,
    known_persons: Iterable[str] = (),
    second_check: Callable[[str], bool] | None = None,
    sources: Iterable[SourceRef] = (),
    room_is_group: bool = False,
    policy: MemoryPolicy | None = None,
) -> LearnOutcome:
    if stmt.source not in ALLOWED_SOURCES:
        raise MemoryEntryError(
            "memory never learns from foreign content", "ASSIST-MEMORY-FOREIGN-SOURCE"
        )
    if mode is LearningMode.OFF:
        return LearnOutcome(None, False, "ASSIST-MEMORY-OFF")
    if blocked_topic(stmt.text):
        return LearnOutcome(None, False, "ASSIST-MEMORY-BLOCKED-TOPIC")
    # ADR 0010: the model check is independent of the list; a failing check flags.
    if second_check is not None:
        try:
            flagged = second_check(stmt.text)
        except Exception:  # noqa: BLE001 - any failure keeps the statement out
            flagged = True
        if flagged:
            return LearnOutcome(None, False, "ASSIST-MEMORY-BLOCKED-TOPIC")
    for name in known_persons:
        if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", stmt.text, re.IGNORECASE):
            raise MemoryEntryError(
                "memory never stores statements about other persons", "ASSIST-MEMORY-OTHER-PERSON"
            )
    silent = mode is LearningMode.SILENT
    label = label_for(sources, room=stmt.room, room_is_group=room_is_group)
    expires = (policy or MemoryPolicy()).expires(stmt.at)
    entry = MemoryEntry(
        owner=owner,
        content=stmt.text.strip(),
        kind=_kind(stmt.text),
        origin_room=stmt.room,
        origin_message=stmt.message_id,
        origin_at=stmt.at,
        label=label.label,
        confirmed=False,
        expires_at=min(expires, stmt.at + DERIVED_TTL_S) if silent else expires,
        derived=silent,
        label_room=label.room,
        source_refs=label.refs,
        data_class=label.data_class,
        purpose=label.purpose,
        created_at=stmt.at,
    )
    code = "ASSIST-MEMORY-DERIVED" if silent else "ASSIST-MEMORY-ASK"
    return LearnOutcome(entry, not silent, code)


def visible_entries(
    entries: Iterable[MemoryEntry], *, room: str, room_is_group: bool
) -> list[MemoryEntry]:
    """The entries a step in `room` may use without any check of a source (FA-54).

    An entry labelled `quelle` is never among them: the turn uses
    `app.core.memory_select.effective_entries`, which takes it only while its
    sources were found visible (ADR 0046).
    """
    usable = [e for e in entries if e.state == ACTIVE]
    if room_is_group:
        return [e for e in usable if e.label == ROOM and e.label_room == room or e.label == PUBLIC]
    return [e for e in usable if e.label in (PERSONAL, PUBLIC)]


TEXT_MAX = 2000


def text_ok(text: str) -> bool:
    """One entry: 1 to 2000 characters, printable apart from line breaks and tabs."""
    return (
        bool(text.strip())
        and len(text) <= TEXT_MAX
        and all(c.isprintable() or c in "\n\t" for c in text)
    )


def by_hand(
    text: str,
    *,
    owner: str,
    mode: LearningMode,
    at: int,
    origin_room: str,
    policy: MemoryPolicy | None = None,
) -> LearnOutcome:
    """An entry the person writes herself in a form (F-ASS-09, ME-48, ASS-47-A3): no model.

    The same checks as a statement in the conversation run first (memory off,
    blocked topics; FA-53). Nothing of the step's context is near a form, so
    the label is `persoenlich`; the person wrote and saved it, which is the
    confirmation. A text that is not one entry gives `ASSIST-API-INVALID`.
    """
    if not text_ok(text):
        return LearnOutcome(None, False, "ASSIST-API-INVALID")
    out = learn(
        Statement(text, "principal", origin_room, "form", at),
        owner=owner,
        mode=LearningMode.ASK if mode is LearningMode.SILENT else mode,
        policy=policy,
    )
    if out.entry is None:
        return out
    entry = replace(out.entry, confirmed=True)
    return LearnOutcome(entry, False, "ASSIST-MEMORY-STORED")


def by_hand_entry(entry: MemoryEntry) -> MemoryEntry:
    """What a store keeps of an entry by hand: the fields the person may not choose are fixed."""
    return replace(
        entry,
        origin_message="form",
        label=PERSONAL,
        label_room=None,
        source_refs=(),
        data_class=DataClass.INTERNAL,
        purpose=PURPOSE_ASSISTANCE,
        confirmed=True,
        derived=False,
        state=ACTIVE,
    )
