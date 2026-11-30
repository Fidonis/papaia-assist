"""Wishes for a group room of the window from the conversation (F-ASS-21, F-ASS-16; ADR 0058).

In a question asked in a group room of the chat window (`room:<id>`), the
planner may call `raum_merken` with a text to keep for the room, and
`raum_erinnerung` with a text and an expression of time. Neither call stores
anything in assist-core, which has no right on the room's tables: the turn
sends one line per wish to the room, carrying the wish as an action. assist-api
carries it out as the person who asked, under the same membership check and
with the same audit row as the room page, and only while the round of the
question is current (ADR 0054).

The checks run in the code, never in the model: exactly the fields named, one
text of bounded length, at most one wish of each kind per message, and no text
taken from what was read in this turn (`from_content`). The sources read in
this turn go along as references (ids only, never a title): a member who may
not open one sees the entry locked, and the room line leaves it out (ASS-26-A3,
ASS-27-A2). A source that cannot be referenced refuses the wish: an entry is
never kept without the source it came from.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.delivery import REFS_MAX, Ref, parse_refs
from app.core.memory_capture import from_content

MEMORY_TOOL = "raum_merken"
REMINDER_TOOL = "raum_erinnerung"
TOOLS = (MEMORY_TOOL, REMINDER_TOOL)
MEMORY = "memory"
REMINDER = "reminder"
KINDS = (MEMORY, REMINDER)
KIND_OF = {MEMORY_TOOL: MEMORY, REMINDER_TOOL: REMINDER}
# The part of the turn's send that carries the action (app.core.turn.SEND_PARTS).
PART = {MEMORY: "room_memory", REMINDER: "room_reminder"}
TEXT_MAX = {MEMORY: 2000, REMINDER: 500}
WHEN_MAX = 200
_KEYS = {
    MEMORY: frozenset({"kind", "text", "refs"}),
    REMINDER: frozenset({"kind", "text", "when", "refs"}),
}
_ARGS = {MEMORY_TOOL: frozenset({"text"}), REMINDER_TOOL: frozenset({"text", "zeitausdruck"})}

_DESCRIPTION = {
    MEMORY_TOOL: (
        "Keep a short note for everyone in this group room, when someone here asks to note "
        "something for the room. Pass only the text to keep."
    ),
    REMINDER_TOOL: (
        "Set a reminder for everyone in this group room, when someone here asks for one. "
        "Pass the text and the expression of time exactly as said (e.g. 'morgen um 10')."
    ),
}
_SCHEMA = {
    MEMORY_TOOL: {
        "type": "object",
        "properties": {"text": {"type": "string", "maxLength": TEXT_MAX[MEMORY]}},
        "required": ["text"],
        "additionalProperties": False,
    },
    REMINDER_TOOL: {
        "type": "object",
        "properties": {
            "text": {"type": "string", "maxLength": TEXT_MAX[REMINDER]},
            "zeitausdruck": {"type": "string", "maxLength": WHEN_MAX},
        },
        "required": ["text", "zeitausdruck"],
        "additionalProperties": False,
    },
}


class SourceLike(Protocol):
    @property
    def catalog_id(self) -> str: ...

    @property
    def resource_type(self) -> str: ...

    @property
    def resource_id(self) -> str: ...


@dataclass(frozen=True)
class RoomAction:
    """A wish for the room as it travels from assist-core to assist-api."""

    kind: str
    text: str
    when: str = ""
    refs: tuple[Ref, ...] = ()

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "text": self.text}
        if self.kind == REMINDER:
            out["when"] = self.when
        out["refs"] = [r.to_json() for r in self.refs]
        return out


def _clean(raw: object, limit: int) -> str | None:
    if not isinstance(raw, str):
        return None
    text = " ".join(raw.split())
    if not 0 < len(text) <= limit:
        return None
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn") for c in text):
        return None
    return text


def parse_action(raw: object) -> RoomAction:
    """Exactly the fields of its kind, bounded texts, at most three references; else ValueError."""
    if not isinstance(raw, Mapping) or raw.get("kind") not in KINDS:
        raise ValueError("action")
    kind = str(raw["kind"])
    if set(raw) != _KEYS[kind]:
        raise ValueError("action")
    text = _clean(raw["text"], TEXT_MAX[kind])
    when = _clean(raw["when"], WHEN_MAX) if kind == REMINDER else ""
    if text is None or when is None:
        raise ValueError("action")
    return RoomAction(kind, text, when, parse_refs(raw["refs"]))


def tool(name: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": name, "description": _DESCRIPTION[name], "parameters": _SCHEMA[name]},
    }


def refs_of(sources: Iterable[SourceLike]) -> tuple[Ref, ...] | None:
    """The sources as references; None when one cannot be referenced or there are too many."""
    out: list[Ref] = []
    for s in sources:
        ref = Ref(s.catalog_id, s.resource_type, s.resource_id)
        if ref not in out:
            out.append(ref)
    try:
        return parse_refs([r.to_json() for r in out])
    except ValueError:
        return None


@dataclass
class RoomActs:
    """The planner's wishes for the room in one turn: at most one of each kind.

    `sources` gives what the gate read in this turn so far.
    """

    sources: Callable[[], Iterable[SourceLike]]
    actions: list[RoomAction] = field(default_factory=list)

    def offered(self) -> list[dict[str, Any]]:
        return [tool(name) for name in TOOLS]

    def call(self, name: str, args: object, *, seen: list[str]) -> dict[str, Any]:
        """The planner's call: what the planner is told; a valid wish is kept for the send."""
        kind = KIND_OF.get(name)
        if kind is None or not isinstance(args, Mapping) or set(args) != _ARGS[name]:
            return {"outcome": "deny", "code": "ASSIST-ROOM-INTENT-INVALID"}
        if any(a.kind == kind for a in self.actions):
            return {"outcome": "deny", "code": "ASSIST-ROOM-INTENT-ONE"}
        text = _clean(args["text"], TEXT_MAX[kind])
        when = _clean(args["zeitausdruck"], WHEN_MAX) if kind == REMINDER else ""
        if text is None or when is None:
            return {"outcome": "deny", "code": "ASSIST-ROOM-INTENT-INVALID"}
        if from_content(text, seen):
            return {"outcome": "deny", "code": "ASSIST-MEMORY-FROM-CONTENT"}
        refs = refs_of(self.sources())
        if refs is None or len(refs) > REFS_MAX:
            return {"outcome": "deny", "code": "ASSIST-ROOM-INTENT-SOURCE"}
        self.actions.append(RoomAction(kind, text, when, refs))
        return {"outcome": "noted", "code": "ASSIST-ROOM-INTENT-NOTED"}
