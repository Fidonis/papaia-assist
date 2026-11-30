"""Starting a workflow of papaia Flow from the conversation (ADR 0029, FA-61).

Flow decides which workflows exist and which of them the person may start;
the organisation releases each one for the assistant. This module is the
part without I/O and without a model:

- which entries of Flow's list can be offered at all (flat inputs of plain
  values, a title without markup);
- which offer a message of the person means (every word of a phrase);
- which value fits a field, and which values the reader proposed stand in
  the person's message as written;
- the card the person confirms, bound to workflow, pin, values and key.

Titles, field labels and phrases are text of the workflow's author. They are
shown to the person inside fixed sentences. The planner never sees them; the
reader, which has no tools, gets field names and labels as data (ADR 0030).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from app.core.approval import params_hash

ACTION = "workflow.start"
MAX_FIELDS = 12
MAX_TEXT = 500
MAX_PHRASES = 12
MAX_CHOICES = 3
LIFETIME_S = 600
FILL_TASK = "fill_fields"

CHOICE = "?choice"
CONFIRM = "?confirm"
MANY = "?many"

_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
_FIELD = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
_KINDS = ("string", "integer", "number", "boolean")
_LINK = re.compile(r"\b[a-z][a-z0-9+.-]*://\S*|\bwww\.\S+", re.IGNORECASE)
_NOT_LABEL = re.compile(r"[^\w .,()&/+-]", re.UNICODE)
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
_ANY_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_CHANGE = re.compile(r"^(.{1,60}?)\s*[:=]\s*(.+)$", re.DOTALL)
_YES = (
    "ja",
    "ja bitte",
    "ja gerne",
    "ja passt",
    "passt",
    "genau",
    "richtig",
    "ok",
    "okay",
    "starten",
    "bitte starten",
    "mach das",
    "yes",
    "yes please",
    "start",
    "go ahead",
)
_NO = ("nein", "no")
# German verbs that part in a main clause: "auslösen" is said "löse ... aus".
_PARTICLES = ("ab", "an", "auf", "aus", "bei", "ein", "los", "mit", "nach", "vor", "weg", "zu")
_PARTED = 4
_CANCEL = ("abbrechen", "cancel", "stopp", "stop")
_TRUE = ("ja", "yes", "true", "wahr")
_FALSE = ("nein", "no", "false", "falsch")
_STEM = 5


class WorkflowError(Exception):
    """Flow or the gate refused; the code is told to the person."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Field:
    name: str
    kind: str
    label: str
    required: bool = False
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    max_length: int = MAX_TEXT


@dataclass(frozen=True)
class Offer:
    workflow: str
    title: str
    fields: tuple[Field, ...]
    phrases: tuple[str, ...]
    pin: str


@dataclass(frozen=True)
class Draft:
    """A start the person has not confirmed yet; kept per room, never longer than its expiry."""

    workflow: str = ""
    pin: str = ""
    key: str = ""
    awaiting: str = ""
    expires: float = 0.0
    values: dict[str, Any] = field(default_factory=dict)
    candidates: tuple[str, ...] = ()
    hash: str = ""
    # Another message came after the card: the next yes shows the card again.
    aside: bool = False
    # The reader did not answer: fields are asked one by one.
    plain: bool = False

    def to_json(self) -> str:
        return json.dumps(self.__dict__, ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_json(cls, raw: str) -> Draft:
        data = json.loads(raw)
        data["candidates"] = tuple(data.get("candidates", ()))
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class WorkflowPort(Protocol):
    """What the turn needs from assist-gate and the store of drafts."""

    async def offered(self) -> list[Offer]:
        """Workflows the person may start that the organisation released."""
        ...

    async def draft(self, room: str) -> Draft | None: ...

    async def keep(self, room: str, draft: Draft | None) -> None: ...

    async def start(self, draft: Draft) -> str:
        """The run's id; raises `WorkflowError`."""
        ...


def label(text: object, limit: int = 80) -> str:
    """Author text as a label: one line, no links, no markup."""
    flat = " ".join(str(text or "").split())
    return _NOT_LABEL.sub("", _LINK.sub("", flat)).strip()[:limit]


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def accept_schema(schema: object) -> tuple[Field, ...] | None:
    """The fields of a flat input of plain values, else None."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return None
    props = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(props, dict) or not isinstance(required, list) or len(props) > MAX_FIELDS:
        return None
    if not set(required) <= set(props):
        return None
    fields = []
    for name, spec in props.items():
        if not isinstance(name, str) or not _FIELD.fullmatch(name) or not isinstance(spec, dict):
            return None
        kind, options = spec.get("type"), spec.get("enum", [])
        if kind not in _KINDS or not isinstance(options, list):
            return None
        if options and (kind != "string" or not all(isinstance(o, str) and o for o in options)):
            return None
        if any(label(o, 60) != o for o in options):
            return None  # an option that is no plain label cannot be typed by the person
        limit = spec.get("maxLength", MAX_TEXT)
        fields.append(
            Field(
                name,
                kind,
                label(spec.get("title"), 60) or name,
                name in required,
                tuple(options),
                _number(spec.get("minimum")),
                _number(spec.get("maximum")),
                min(limit, MAX_TEXT) if isinstance(limit, int) and limit > 0 else MAX_TEXT,
            )
        )
    return tuple(fields)


def pin_of(entry: dict[str, Any]) -> str:
    """Changes with anything the person or the organisation relied on.

    The example phrases are part of the release in Flow and so of its digest;
    they are not pinned on their own (ADR 0059).
    """
    relied = {k: entry.get(k) for k in ("workflow", "title", "input_schema", "digest")}
    canon = json.dumps(relied, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canon.encode()).hexdigest()


def offer_from(entry: object) -> Offer | None:
    """One entry of Flow's list as an offer, or None if it cannot be offered."""
    if not isinstance(entry, dict):
        return None
    name, title = entry.get("workflow"), label(entry.get("title"))
    fields = accept_schema(entry.get("input_schema"))
    if not isinstance(name, str) or not _NAME.fullmatch(name) or fields is None:
        return None
    raw = entry.get("examples", [])
    phrases = [label(p) for p in raw if isinstance(p, str)] if isinstance(raw, list) else []
    return Offer(
        name, title or name, fields, tuple(p for p in phrases if p)[:MAX_PHRASES], pin_of(entry)
    )


def _stems(text: str) -> set[str]:
    return {w.lower()[:_STEM] for w in _WORD.findall(text)}


def _said(word: str, stems: set[str], words: set[str]) -> bool:
    """Whether a word of a phrase occurs in the message, also as a parted verb."""
    if word[:_STEM] in stems:
        return True
    for p in _PARTICLES:
        rest = word[len(p) :]
        parted = word.startswith(p) and p in words and len(rest) >= _PARTED
        if parted and any(w.startswith(rest[:_PARTED]) for w in words):
            return True
    return False


def _phrase(text: str, offer: Offer) -> tuple[str, ...]:
    """The longest phrase (or the title) every word of which the message has."""
    words = {w.lower() for w in _ANY_WORD.findall(text)}
    stems = _stems(text)
    best: tuple[str, ...] = ()
    for phrase in (*offer.phrases, offer.title):
        needed = tuple(w.lower() for w in _WORD.findall(phrase))
        if len(needed) > len(best) and all(_said(w, stems, words) for w in needed):
            best = needed
    return best


def match(text: str, offers: list[Offer]) -> list[Offer]:
    """Offers one of whose phrases (or whose title) is in the message word for word.

    Every word of the phrase must occur, compared by its first letters, so
    "Bestellungen" meets "Bestellung" and "löse ... aus" meets "auslösen".
    One shared word is no request.
    """
    scored = [(len(_phrase(text, o)), o) for o in offers]
    top = max((s for s, _ in scored), default=0)
    return [o for s, o in scored if s and s == top][:MAX_CHOICES]


def rest_of(text: str, offer: Offer) -> str:
    """The message without the words that named the workflow."""
    phrase = _phrase(text, offer)
    stems = {w[:_STEM] for w in phrase}
    parted = {p for w in phrase for p in _PARTICLES if w.startswith(p)}
    parted |= {w[len(p) :][:_PARTED] for w in phrase for p in parted if w.startswith(p)}
    kept = []
    for token in text.split():
        bare = token.strip(".,;:!?()\"'").lower()
        named = bare[:_STEM] in stems or bare in parted or bare[:_PARTED] in parted
        if not (named and _ANY_WORD.fullmatch(bare)):
            kept.append(token)
    return " ".join(kept)


def fill_request(fields: tuple[Field, ...], text: str) -> str:
    """What the reader gets: the open fields and the person's message, both as data."""
    lines = [
        f"- {f.name}: {f.label} ({' | '.join(f.options) if f.options else f.kind})" for f in fields
    ]
    return "FIELDS:\n" + "\n".join(lines) + "\n\nMESSAGE:\n" + text


def _stands_in(f: Field, value: Any, text: str) -> bool:
    if f.kind in ("integer", "number"):
        found = {float(n.replace(",", ".")) for n in _NUMBER.findall(text)}
        return float(value) in found
    return " ".join(str(value).lower().split()) in " ".join(text.lower().split())


def grounded(fields: tuple[Field, ...], text: str, proposed: object) -> dict[str, Any]:
    """Proposed values that fit their field and stand in the message as written.

    The reader only points at parts of what the person wrote: a value it made
    up, a field it does not know and a second value for one field are dropped.
    """
    by_name = {f.name: f for f in fields if f.kind != "boolean"}
    out: dict[str, Any] = {}
    for item in proposed if isinstance(proposed, list) else []:
        if not isinstance(item, dict):
            continue
        f = by_name.get(str(getattr(item.get("field"), "text", item.get("field"))))
        raw = getattr(item.get("value"), "text", item.get("value"))
        if f is None or f.name in out or not isinstance(raw, str):
            continue
        v = parse_value(f, raw)
        if v is not None and _stands_in(f, v, text):
            out[f.name] = v
    return out


def change_of(fields: tuple[Field, ...], text: str) -> tuple[Field, Any | None] | None:
    """A field named by its label and its new value, as in "Menge: 6" on the card.

    The value is None if it does not fit; None if the message names no field.
    """
    found = _CHANGE.fullmatch(text.strip())
    if not found:
        return None
    named = found.group(1).strip().lower()
    f = next((x for x in fields if named in (x.label.lower(), x.name.lower())), None)
    return (f, parse_value(f, found.group(2))) if f else None


def parse_value(f: Field, text: str) -> Any | None:  # noqa: PLR0911 - one exit per kind
    """The message as a value of the field, or None if it does not fit."""
    t = " ".join(text.split())
    if not t:
        return None
    if f.kind == "boolean":
        low = t.lower().rstrip(".!")
        return True if low in _TRUE else False if low in _FALSE else None
    if f.kind in ("integer", "number"):
        try:
            n = float(t.replace(" ", "").replace(",", "."))
        except ValueError:
            return None
        if f.kind == "integer" and n != int(n):
            return None
        if (f.minimum is not None and n < f.minimum) or (f.maximum is not None and n > f.maximum):
            return None
        return int(n) if f.kind == "integer" else n
    if f.options:
        return next((o for o in f.options if o.lower() == t.lower()), None)
    return t if len(t) <= f.max_length else None


def decision_of(text: str) -> str | None:
    """ "yes", "no" or "cancel" for the fixed words, else None."""
    low = " ".join(text.lower().replace(",", " ").split()).rstrip(".! ")
    if low in _CANCEL:
        return "cancel"
    if low in _NO:
        return "no"
    return "yes" if low in _YES else None


def missing(offer: Offer, draft: Draft) -> tuple[Field, ...]:
    return tuple(f for f in offer.fields if f.required and f.name not in draft.values)


def key_of(assistant: str, room: str, message_id: str, workflow: str) -> str:
    """Idempotency key of the start: one request of the person, one run."""
    raw = f"{assistant}|{room}|{message_id}|{workflow}"
    return "assist-" + hashlib.sha256(raw.encode()).hexdigest()[:40]


def bound(draft: Draft) -> str:
    return params_hash(
        ACTION,
        {"workflow": draft.workflow, "pin": draft.pin, "input": draft.values, "key": draft.key},
    )


def with_card(draft: Draft) -> Draft:
    """The draft waiting for the person's yes, bound to exactly what the card shows."""
    carded = replace(draft, awaiting=CONFIRM, aside=False)
    return replace(carded, hash=bound(carded))
