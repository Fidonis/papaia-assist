"""Reminders on an occasion: a document comes into the archive (F-ASS-13, d&a 2.8; ADR 0047).

A rule names a correspondent of the archive (required), and optionally a
document type and a tag, by the ids the archive's tool server lists for the
person. Names that person does not see are never offered, so a rule cannot
name them. The same structure gives the sentence shown before saving and the
condition that is checked (`render_condition`, `read_condition`).

The due service plans one `occasion_check` job per rule; when it comes,
assist-api asks the archive through assist-gate with the person's own
delegation `assist.event`: a token with her `sub` and exactly one audience,
never a service account (ASS-15-A6). What she may not read the archive does
not return. Before a line is shown, the gate checks the document once more
with her token; a document she cannot see gives no line and leaves no row
(ASS-15-A2). A one-time rule ends with its first line, a recurring one shows
at most one line per document (ASS-15-A3). Without the delegation the rule is
held and the person gets exactly one notice (ASS-15-A5).

The line carries the reference `{catalog_id, resource_type, resource_id}` and
the person's own text, never content of the document (ASS-17).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from app.channels.web import WebChat
from app.core.reminders import (
    LINE,
    MAX_ACTIVE,
    Job,
    Outcome,
    Question,
    ReminderError,
    ReminderStore,
    Stopped,
    Watch,
    clean_text,
    stamp,
)
from app.i18n.catalog import translate

KIND = "occasion_check"
OPERATION = "search_documents"
RESOURCE = "document"
PURPOSE = "assist.event"
MODES = ("einmalig", "wiederkehrend")
# About every 5 minutes (d&a F-A08), set per installation within these bounds.
CHECK_S = 300
CHECK_BOUNDS = (60, 3600)
# The kinds of names a condition uses, as the archive lists them for the person.
KINDS = ("correspondent", "document_type", "tag")
_FIELDS = {
    "correspondent_id": "correspondent",
    "document_type_id": "document_type",
    "tag_id": "tag",
}
_ID_MAX = 2**31 - 1
CATALOG_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
RESOURCE_ID = re.compile(r"[1-9][0-9]{0,9}")
MARKER_MAX = 64
_STORED = {"integration", "operation", "condition", "mode", "watermark"}

FROM = "When a document from {correspondent} arrives in the archive"
FROM_TYPE = (
    "When a document from {correspondent} of the type {document_type} arrives in the archive"
)
TAGGED = "When a document from {correspondent} with the tag {tag} arrives in the archive"
FROM_TYPE_TAGGED = (
    "When a document from {correspondent} of the type {document_type} with the tag {tag}"
    " arrives in the archive"
)
CHECKED = "Checked about every {n} minutes."
REFERENCE = "Reference: document {id} in the archive"
HELD = (
    'Your reminder "{text}" is held: the authorisation for occasions was withdrawn. '
    "Grant it again or cancel the reminder in My area."
)
GONE = (
    'Your reminder "{text}" is held: the system it watches is no longer installed. '
    "Cancel the reminder in My area."
)
CHANNEL = "Chat"


class OccasionHeldError(PermissionError):
    """The person's delegation `assist.event` is missing, revoked or ended."""


class OccasionGoneError(LookupError):
    """The catalog no longer names the entry the rule watches: its add-on was removed."""


@dataclass(frozen=True)
class Condition:
    correspondent_id: int
    document_type_id: int | None = None
    tag_id: int | None = None

    def as_dict(self) -> dict[str, int | None]:
        return {
            "correspondent_id": self.correspondent_id,
            "document_type_id": self.document_type_id,
            "tag_id": self.tag_id,
        }


@dataclass(frozen=True)
class Occasion:
    catalog_id: str
    condition: Condition
    mode: str
    watermark: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "integration": self.catalog_id,
            "operation": OPERATION,
            "condition": self.condition.as_dict(),
            "mode": self.mode,
            "watermark": stamp(self.watermark),
        }


@dataclass(frozen=True)
class Event:
    """A document the archive returned for the person: ids and times only."""

    catalog_id: str
    resource_id: str
    at: datetime
    marker: str

    def reference(self) -> dict[str, str]:
        return {
            "catalog_id": self.catalog_id,
            "resource_type": RESOURCE,
            "resource_id": self.resource_id,
        }


class Source(Protocol):
    """The archive through assist-gate, always with the person's own delegation."""

    async def search(self, person: str, occasion: Occasion) -> list[Event]:
        """New documents of the condition she may read; OccasionHeldError without delegation."""
        ...

    async def visible(self, person: str, event: Event) -> bool:
        """Whether the person may read the document now (the check at delivery)."""
        ...


Names = Mapping[str, Mapping[int, str]]


def _id(value: object) -> int | None:
    if type(value) is not int or not 1 <= value <= _ID_MAX:
        raise ReminderError("ASSIST-OCCASION-CONDITION")
    return value


def parse_condition(obj: object) -> Condition:
    """The condition of a request or of a row; unknown fields and wrong types are refused."""
    if (
        not isinstance(obj, Mapping)
        or not set(obj) <= set(_FIELDS)
        or "correspondent_id" not in obj
    ):
        raise ReminderError("ASSIST-OCCASION-CONDITION")
    optional = [None if obj.get(f) is None else _id(obj[f]) for f in ("document_type_id", "tag_id")]
    correspondent = _id(obj["correspondent_id"])
    assert correspondent is not None  # noqa: S101 - _id never gives None
    return Condition(correspondent, optional[0], optional[1])


def parse_occasion(obj: object) -> Occasion:
    if (
        not isinstance(obj, Mapping)
        or set(obj) != _STORED
        or obj["operation"] != OPERATION
        or obj["mode"] not in MODES
        or not isinstance(obj["integration"], str)
        or not CATALOG_ID.fullmatch(obj["integration"])
        or not isinstance(obj["watermark"], str)
    ):
        raise ReminderError("ASSIST-OCCASION-CONDITION")
    try:
        mark = datetime.strptime(obj["watermark"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ReminderError("ASSIST-OCCASION-CONDITION") from None
    return Occasion(obj["integration"], parse_condition(obj["condition"]), obj["mode"], mark)


def _template(c: Condition) -> str:
    if c.document_type_id is None:
        return FROM if c.tag_id is None else TAGGED
    return FROM_TYPE if c.tag_id is None else FROM_TYPE_TAGGED


def render_condition(c: Condition, names: Names, lang: str) -> str:
    """The sentence of a condition (UXA-B11); `read_condition` gives the structure back."""
    shown = {
        "correspondent": names["correspondent"][c.correspondent_id],
        "document_type": names["document_type"][c.document_type_id] if c.document_type_id else "",
        "tag": names["tag"][c.tag_id] if c.tag_id else "",
    }
    return translate(_template(c), lang).format(**shown)


def _unique(kind: str, name: str, names: Names) -> int | None:
    found = [i for i, n in names.get(kind, {}).items() if n == name]
    return found[0] if len(found) == 1 else None


def read_condition(sentence: str, names: Names, lang: str) -> Condition | None:
    """The structure of a sentence `render_condition` made; None for any other sentence."""
    for template in (FROM_TYPE_TAGGED, FROM_TYPE, TAGGED, FROM):
        pattern = re.escape(translate(template, lang))
        for kind in KINDS:
            pattern = pattern.replace(re.escape("{" + kind + "}"), f"(?P<{kind}>.+)")
        found = re.fullmatch(pattern, sentence)
        if found is None:
            continue
        ids = {k: _unique(k, v, names) for k, v in found.groupdict().items()}
        if None in ids.values() or "correspondent" not in ids:
            continue
        c = Condition(ids["correspondent"] or 0, ids.get("document_type"), ids.get("tag"))
        if render_condition(c, names, lang) == sentence:
            return c
    return None


def checked_line(check_s: int, lang: str) -> str:
    return translate(CHECKED, lang).format(n=max(1, round(check_s / 60)))


@dataclass(frozen=True)
class OccasionCard:
    """The card "Erinnerung anlegen?" of an occasion: the sentence before saving."""

    text: str
    catalog_id: str
    condition: Condition
    mode: str
    sentence: str
    check_s: int = CHECK_S
    id: str = ""

    def as_dict(self, lang: str) -> dict[str, Any]:
        shown: dict[str, Any] = {
            "text": self.text,
            "trigger": "anlass",
            "condition": self.sentence,
            "check": checked_line(self.check_s, lang),
            "mode": self.mode,
            "channel": CHANNEL,
            "structure": self.condition.as_dict(),
        }
        if self.id:
            shown["id"] = self.id
        return shown


def propose(  # noqa: PLR0913 - the rule as the person words it
    text: str,
    condition: object,
    mode: str,
    names: Names,
    *,
    catalog_id: str,
    lang: str,
    check_s: int = CHECK_S,
) -> OccasionCard | Question:
    """The card of a rule, or a question; only names the person sees may be used."""
    clean = clean_text(text)
    if clean is None:
        return Question("ASSIST-REMINDER-TEXT")
    if mode not in MODES:
        return Question("ASSIST-OCCASION-MODE")
    try:
        c = parse_condition(condition)
    except ReminderError as exc:
        return Question(exc.code)
    for field_name, kind in _FIELDS.items():
        value = getattr(c, field_name)
        if value is not None and value not in names.get(kind, {}):
            return Question("ASSIST-OCCASION-UNKNOWN")
    sentence = render_condition(c, names, lang)
    return OccasionCard(clean, catalog_id, c, mode, sentence, check_s)


async def create(  # noqa: PLR0913 - the confirmed card with its context
    store: ReminderStore,
    owner: str,
    card: OccasionCard,
    *,
    now: datetime,
    zone: ZoneInfo,
    max_active: int = MAX_ACTIVE,
) -> OccasionCard:
    """Save the confirmed card; the first check comes one interval later."""
    occasion = Occasion(card.catalog_id, card.condition, card.mode, now)
    saved = await store.create_occasion(
        owner,
        card.text,
        occasion.as_dict(),
        zone.key,
        check_at=now + timedelta(seconds=card.check_s),
        max_active=max_active,
    )
    return OccasionCard(
        card.text, card.catalog_id, card.condition, card.mode, card.sentence, card.check_s, saved.id
    )


def line(w: Watch, event: Event, lang: str) -> str:
    """Her own text and the reference; never a word of the document."""
    head = translate(LINE, lang).format(text=w.text)
    return f"{head}\n{translate(REFERENCE, lang).format(id=event.resource_id)}"


def _valid(event: Event, catalog_id: str) -> bool:
    return (
        event.catalog_id == catalog_id
        and RESOURCE_ID.fullmatch(event.resource_id) is not None
        and len(event.marker) <= MARKER_MAX
    )


async def check(  # noqa: PLR0913 - one job with what it reaches
    store: ReminderStore,
    source: Source,
    chat: WebChat,
    job: Job,
    *,
    now: datetime,
    stopped: Stopped,
    check_s: int = CHECK_S,
    lang: str = "de",
    delivered_to: Callable[[str], None] | None = None,
    held_for: Callable[[str], None] | None = None,
) -> Outcome:
    """One check of one rule (the job `occasion_check`)."""
    w = await store.watch(job.job_id, now)
    if isinstance(w, str):
        return w
    if await stopped(w.owner):
        return "stopped"
    occasion = parse_occasion(w.occasion)
    try:
        found = await source.search(w.owner, occasion)
    except OccasionHeldError:
        return await _hold(store, chat, w, now=now, lang=lang, held_for=held_for)
    except OccasionGoneError:
        # The add-on was removed: the rule waits, nothing is asked anywhere else (ASS-28-A6).
        return await _hold(store, chat, w, now=now, lang=lang, held_for=held_for, text=GONE)
    mark, ended = occasion.watermark, False
    for event in sorted(found, key=lambda e: (e.at, e.resource_id)):
        if not _valid(event, occasion.catalog_id):
            continue
        mark = max(mark, event.at)
        if await store.seen_resource(w.owner, w.reminder_id, event.resource_id):
            continue
        try:
            shown = await source.visible(w.owner, event)
        except OccasionHeldError:
            return await _hold(store, chat, w, now=now, lang=lang, held_for=held_for)
        except OccasionGoneError:
            return await _hold(store, chat, w, now=now, lang=lang, held_for=held_for, text=GONE)
        if not shown:
            # Nothing is kept of a document she cannot read: no line, no row.
            continue
        key = f"occasion:{w.reminder_id}:{event.resource_id}"
        added = await chat.add(w.owner, "assistant", line(w, event, lang), key)
        ended = occasion.mode == "einmalig"
        await store.occasion_delivered(
            w, event.resource_id, event.marker, key=key, now=now, end=ended
        )
        if delivered_to is not None and added is not None:
            delivered_to(w.owner)
        if ended:
            break
    next_at = None if ended else now + timedelta(seconds=check_s)
    await store.checked(w, watermark=stamp(mark), next_at=next_at, now=now)
    return "delivered" if ended else "settled"


async def _hold(  # noqa: PLR0913
    store: ReminderStore,
    chat: WebChat,
    w: Watch,
    *,
    now: datetime,
    lang: str,
    held_for: Callable[[str], None] | None,
    text: str = HELD,
) -> Outcome:
    """The rule is held, and the person learns it exactly once (ASS-15-A5, ASS-28-A6)."""
    if await store.hold(w, now=now):
        text = translate(text, lang).format(text=w.text)
        await chat.add(w.owner, "assistant", text, f"occasion-held:{w.reminder_id}:{w.version}")
        if held_for is not None:
            held_for(w.owner)
    return "settled"
