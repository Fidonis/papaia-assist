"""Reminders of the person from the conversation (F-ASS-12, ASS-13-A1, ASS-18-A5; ADR 0044, 0062).

In the person's direct conversation of the chat window, the planner may call
`erinnern` with a text and an expression of time, `erinnerungen_zeigen`
without arguments, and `erinnerung_verschieben` with a word of the
reminder's text and an expression of time. The time reader of the code
reads German, so the planner passes the expression in German words, as said
or translated word for word; it never computes a date. None of the calls stores or
reads anything in assist-core, which has no right on the table of
reminders: the turn sends one line to the person's direct room that carries
the wish as an action. assist-api resolves the expression with the code's
time reader in the zone of the installation, never with a moment the model
names, and shows a card ("Erinnerung anlegen?" or the confirmation of the
move) or the list. A reminder is saved or moved only by the person's button
on the card, with the checks and the audit row of the card's form.

The checks run in the code, never in the model: exactly the fields named,
bounded texts without control characters, one wish per message, and no
reminder text taken from what was read in this turn (`from_content`).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.core.delivery import Ref, parse_refs
from app.core.memory_capture import from_content
from app.core.reminders import TEXT_MAX
from app.core.room_intents import SourceLike, refs_of

CREATE_TOOL = "erinnern"
LIST_TOOL = "erinnerungen_zeigen"
MOVE_TOOL = "erinnerung_verschieben"
TOOLS = (CREATE_TOOL, LIST_TOOL, MOVE_TOOL)
CREATE = "reminder_create"
LIST = "reminder_list"
MOVE = "reminder_move"
KINDS = (CREATE, LIST, MOVE)
KIND_OF = {CREATE_TOOL: CREATE, LIST_TOOL: LIST, MOVE_TOOL: MOVE}
# The part of the turn's send that carries the wish (app.core.turn).
PART = "reminder"
WHEN_MAX = 200
TARGET_MAX = 200
LANGS = ("de", "en")
_ARGS = {
    CREATE_TOOL: frozenset({"text", "zeitausdruck"}),
    LIST_TOOL: frozenset(),
    MOVE_TOOL: frozenset({"ziel", "zeitausdruck"}),
}
# A reminder holds at most this many references (the column's limit).
REFS_MAX = 3
_KEYS = {
    CREATE: frozenset({"kind", "lang", "text", "when"}),
    LIST: frozenset({"kind", "lang"}),
    MOVE: frozenset({"kind", "lang", "target", "when"}),
}
# What the turn sends as the text of the wish: channels without the window show it.
NOTED_TEXT = {
    CREATE: "A card to create the reminder follows.",
    LIST: "Your reminders follow.",
    MOVE: "A card to move the reminder follows.",
}

_DESCRIPTION = {
    CREATE_TOOL: (
        "Call this when the person asks to be reminded of something at a time, in any wording."
        " Pass the core text of the reminder in the person's words and the expression of time"
        " as said, in German words (e.g. 'morgen um neun'; 'in two hours' as 'in zwei"
        " Stunden'). Never compute a date yourself. Nothing is stored until the person"
        " confirms a card."
    ),
    LIST_TOOL: "Call this when the person asks to see their reminders. Pass no arguments.",
    MOVE_TOOL: (
        "Call this when the person asks to move one of their reminders to another time. Pass a"
        " word of the reminder's text as 'ziel' and the new expression of time as said, in"
        " German words. Nothing changes until the person confirms a card."
    ),
}
_SCHEMA: dict[str, dict[str, Any]] = {
    CREATE_TOOL: {
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": TEXT_MAX},
            "zeitausdruck": {"type": "string", "minLength": 1, "maxLength": WHEN_MAX},
        },
        "required": ["text", "zeitausdruck"],
        "additionalProperties": False,
    },
    LIST_TOOL: {"type": "object", "properties": {}, "additionalProperties": False},
    MOVE_TOOL: {
        "type": "object",
        "properties": {
            "ziel": {"type": "string", "minLength": 1, "maxLength": TARGET_MAX},
            "zeitausdruck": {"type": "string", "minLength": 1, "maxLength": WHEN_MAX},
        },
        "required": ["ziel", "zeitausdruck"],
        "additionalProperties": False,
    },
}


def tool(name: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": name, "description": _DESCRIPTION[name], "parameters": _SCHEMA[name]},
    }


def _clean(raw: object, limit: int) -> str | None:
    if not isinstance(raw, str):
        return None
    text = " ".join(raw.split())
    if not 0 < len(text) <= limit:
        return None
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn") for c in text):
        return None
    return text


@dataclass(frozen=True)
class ReminderAction:
    """A wish about the person's reminders as it travels from assist-core to assist-api."""

    kind: str
    lang: str
    text: str = ""
    when: str = ""
    target: str = ""
    # The sources the step or the recent turns showed before the text was
    # written: ids only. The reminder's text then has the label `quelle` and a
    # mail carries a fixed sentence instead (ISB-B06, ASS-17-A5).
    refs: tuple[Ref, ...] = ()

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "lang": self.lang}
        if self.kind == CREATE:
            out |= {"text": self.text, "when": self.when}
            if self.refs:
                out["refs"] = [r.to_json() for r in self.refs]
        elif self.kind == MOVE:
            out |= {"target": self.target, "when": self.when}
        return out


def is_reminder_action(raw: object) -> bool:
    return isinstance(raw, Mapping) and raw.get("kind") in KINDS


def parse_action(raw: object) -> ReminderAction:
    """Exactly the fields of its kind, a known language and bounded texts; else ValueError."""
    if not isinstance(raw, Mapping) or raw.get("kind") not in KINDS:
        raise ValueError("action")
    kind = str(raw["kind"])
    keys = set(raw) - ({"refs"} if kind == CREATE else set())
    if keys != _KEYS[kind] or raw["lang"] not in LANGS:
        raise ValueError("action")
    if kind == LIST:
        return ReminderAction(kind, str(raw["lang"]))
    when = _clean(raw["when"], WHEN_MAX)
    other = _clean(raw["text"], TEXT_MAX) if kind == CREATE else _clean(raw["target"], TARGET_MAX)
    if when is None or other is None:
        raise ValueError("action")
    if kind == CREATE:
        refs = parse_refs(raw.get("refs", []))
        if len(refs) > REFS_MAX:
            raise ValueError("refs")
        return ReminderAction(kind, str(raw["lang"]), text=other, when=when, refs=refs)
    return ReminderAction(kind, str(raw["lang"]), when=when, target=other)


@dataclass
class ReminderActs:
    """The planner's wishes about the person's reminders in one turn: at most one."""

    lang: str
    # What the gate read in this turn so far and the recent turns showed.
    sources: Callable[[], Iterable[SourceLike]] = tuple
    actions: list[ReminderAction] = field(default_factory=list)

    def offered(self) -> list[dict[str, Any]]:
        return [tool(name) for name in TOOLS]

    def call(self, name: str, args: object, *, seen: list[str]) -> dict[str, Any]:
        """The planner's call: what the planner is told; a valid wish is kept for the send."""
        kind = KIND_OF.get(name)
        if kind is None or not isinstance(args, Mapping) or set(args) != _ARGS[name]:
            return {"outcome": "deny", "code": "ASSIST-REMINDER-INTENT-INVALID"}
        if self.actions:
            return {"outcome": "deny", "code": "ASSIST-REMINDER-INTENT-ONE"}
        lang = self.lang if self.lang in LANGS else "de"
        if kind == LIST:
            self.actions.append(ReminderAction(kind, lang))
            return {"outcome": "noted", "code": "ASSIST-REMINDER-INTENT-NOTED"}
        when = _clean(args["zeitausdruck"], WHEN_MAX)
        if kind == MOVE:
            target = _clean(args["ziel"], TARGET_MAX)
            if when is None or target is None:
                return {"outcome": "deny", "code": "ASSIST-REMINDER-INTENT-INVALID"}
            self.actions.append(ReminderAction(kind, lang, when=when, target=target))
            return {"outcome": "card", "code": "ASSIST-REMINDER-INTENT-CARD"}
        text = _clean(args["text"], TEXT_MAX)
        if when is None or text is None:
            return {"outcome": "deny", "code": "ASSIST-REMINDER-INTENT-INVALID"}
        if from_content(text, seen):
            # A reminder holds the person's words, never a sentence of what was read.
            return {"outcome": "deny", "code": "ASSIST-MEMORY-FROM-CONTENT"}
        refs = refs_of(self.sources())
        if refs is None or len(refs) > REFS_MAX:
            # A text written after sources that cannot all be named is not kept.
            return {"outcome": "deny", "code": "ASSIST-REMINDER-INTENT-SOURCE"}
        self.actions.append(ReminderAction(kind, lang, text=text, when=when, refs=refs))
        return {"outcome": "card", "code": "ASSIST-REMINDER-INTENT-CARD"}
