"""Writing tools of the platform behind a card (F-ASS-25; ASS-30, PLT-72; ADR 0055).

The planner may propose a call of a tool whose catalog entry declares a
write, a send, a delete or no known effect. The turn never carries it out:
assist-gate checks the call and prepares a card with the action, the server,
the target's current title read with the person's own token, and the values.
The card goes to the person's direct conversation only; in a group room the
room gets a fixed line that the card waits there.

Only the person's answer "Ausführen" (or "Execute") carries the call out, by
the card's id: the gate calls once per card, whatever comes again, and writes
one audit row with the correlation id it also hands to the tool server.
"Abbrechen" (or "Cancel") and any other message drop the card; a card waits
at most `LIFETIME_S` seconds in this process. A model's text never answers a
card, and a repeated answer after the call says so instead of calling again.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.core.memory_capture import Said
from app.core.platform_tools import SERVER_NAME, TOOL_NAME, ToolError
from app.errors import message
from app.i18n.catalog import translate

LIFETIME_S = 600
# The code of a card line; the chat window draws it with its buttons.
CARD_WRITE = "ASSIST-TOOLS-CARD"
CARD_LABEL = "write"
# Between the parts of a card in one line; never part of a value.
SEP = " · "
MAX_CONTENT = 2000

HEADING = "Confirm: {action}"
SERVER = "Connection: {server}"
TARGET = "Target: {title} ({id})"
TARGET_ID = "Target: {id}"
ON_BEHALF = "Assistant acts in your name."
ANSWERS = 'Answer "Execute" or "Cancel".'
ELSEWHERE = (
    "This action can only be confirmed in the conversation with you alone. Assistant has sent"
    " you a card there."
)
DONE = "Done: {action}. Reference: {reference}"
DONE_IN_ROOM = "Action carried out by {name}."
CANCELLED = "Cancelled. Nothing was changed."
EXPIRED = "This card has expired. Nothing was changed. Please ask again."
ALREADY = "This action was already carried out. It was not carried out again."

_EXECUTE = frozenset({"ausführen", "ausfuehren", "execute"})
_CANCEL = frozenset({"abbrechen", "cancel"})
_TEXT = re.compile(r"[^\x00-\x1f\x7f-\x9f]{1,200}")
_CARD_ID = re.compile(r"[A-Za-z0-9_-]{32}")

Journal = Callable[[str, dict[str, Any]], None]
Confirm = Callable[[str], Awaitable[Mapping[str, Any]]]


def answer_of(text: str) -> str | None:
    """The answer to a write card: execute or cancel; None for any other message."""
    word = text.strip().strip(".!").strip().casefold()
    if word in _EXECUTE:
        return "execute"
    if word in _CANCEL:
        return "cancel"
    return None


def _text(value: object) -> str:
    """A part of a card from the gate: one line of 1 to 200 printable characters, else empty."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.replace("·", "-").split())
    return text if _TEXT.fullmatch(text) else ""


@dataclass(frozen=True)
class Shown:
    """What a card of the gate shows, checked: action, server, target and values."""

    card: str
    server_name: str  # the server and the tool by name, for the log only
    tool_name: str
    action: str
    server: str
    target_id: str
    target_title: str
    values: tuple[tuple[str, str], ...]

    @classmethod
    def of(cls, data: Mapping[str, Any], lang: str) -> Shown | None:
        """The card as the gate answered it, or None when any part is not as agreed."""
        card = data.get("card")
        titles, server = data.get("action"), data.get("server")
        if not isinstance(card, str) or not _CARD_ID.fullmatch(card):
            return None
        action = _text(titles.get(lang) or titles.get("en")) if isinstance(titles, Mapping) else ""
        where = _text(server.get(lang) or server.get("en")) if isinstance(server, Mapping) else ""
        target = data.get("target")
        tid = title = ""
        if isinstance(target, Mapping):
            tid, title = _text(target.get("id")), _text(target.get("title"))
            if not tid:
                return None
        elif target is not None:
            return None
        raw = data.get("values")
        values = []
        for v in raw if isinstance(raw, list) else []:
            name = _text(v.get("name")) if isinstance(v, Mapping) else ""
            value = _text(v.get("value")) if isinstance(v, Mapping) else ""
            if not name or not value:
                return None
            values.append((name, value))
        called = data.get("tool")
        server_name = called.get("server") if isinstance(called, Mapping) else None
        tool_name = called.get("name") if isinstance(called, Mapping) else None
        if not isinstance(server_name, str) or not SERVER_NAME.fullmatch(server_name):
            return None
        if not isinstance(tool_name, str) or not TOOL_NAME.fullmatch(tool_name):
            return None
        if not action or not where:
            return None
        return cls(card, server_name, tool_name, action, where, tid, title, tuple(values))


@dataclass
class WriteCard:
    shown: Shown
    room: str  # the person's direct room, where the card waits
    origin: str  # the room the request came from
    heading: str
    shown_at: float
    done: bool = False


@dataclass
class PendingWrites:
    """Write cards waiting for the person's answer, one per room (only in this process)."""

    open: dict[str, WriteCard] = field(default_factory=dict)


@dataclass
class WriteCards:
    """The write side of the person's turns (built by the runtime per turn)."""

    pending: PendingWrites
    confirm: Confirm
    lang: str
    journal: Journal
    clock: Callable[[], float]
    # The person's name as the room may read it after the call (ASS-30-A5).
    name: str

    def _t(self, source: str, **values: str) -> str:
        return translate(source, self.lang).format(**values)

    def show(self, data: Mapping[str, Any], *, room: str, origin: str) -> Said | None:
        """The card in the person's direct room; None when the gate's card does not fit."""
        shown = Shown.of(data, self.lang)
        if shown is None:
            self.journal("tool.card_invalid", {})
            return None
        heading = self._t(HEADING, action=shown.action)
        parts = [heading, self._t(SERVER, server=shown.server)]
        if shown.target_id:
            parts.append(
                self._t(TARGET, title=shown.target_title, id=shown.target_id)
                if shown.target_title
                else self._t(TARGET_ID, id=shown.target_id)
            )
        parts += [f"{name}: {value}" for name, value in shown.values]
        content = SEP.join(parts)[:MAX_CONTENT]
        self.pending.open[room] = WriteCard(shown, room, origin, heading, self.clock())
        self.journal("tool.card", {})
        text = "\n".join([*parts, self._t(ON_BEHALF), self._t(ANSWERS)])
        return Said(text, CARD_WRITE, content, CARD_LABEL)

    def elsewhere(self) -> str:
        """The fixed line in a group room: the card waits in the direct conversation."""
        return self._t(ELSEWHERE)

    async def reply(self, text: str, *, room: str) -> list[tuple[str, Said]] | None:
        """The answer to the card waiting in `room`: lines by room, or None if it is none."""
        card = self.pending.open.get(room)
        if card is None:
            return None
        answer = answer_of(text)
        if answer is None:
            # Any other message drops the card and goes its usual way.
            del self.pending.open[room]
            if not card.done:
                self.journal("tool.card_dropped", {})
            return None
        if self.clock() - card.shown_at > LIFETIME_S:
            del self.pending.open[room]
            return [(room, Said(self._t(EXPIRED)))]
        if card.done:
            # A double click or a repeated answer: never a second call (ASS-30-A7).
            return [(room, Said(self._t(ALREADY)))]
        if answer == "cancel":
            del self.pending.open[room]
            self.journal("tool.card_cancelled", {})
            return [(room, Said(self._t(CANCELLED)))]
        card.done = True
        return await self._execute(card)

    async def _execute(self, card: WriteCard) -> list[tuple[str, Said]]:
        try:
            out = dict(await self.confirm(card.shown.card))
        except ToolError as exc:
            out = {"outcome": "refused", "code": exc.code, "correlation_id": ""}
        code, cid = str(out.get("code") or ""), str(out.get("correlation_id") or "")
        done = out.get("outcome") == "done"
        # The assistant's log: room, server, tool, target id, outcome and
        # correlation id; no value and no title (ASS-30-A2).
        self.journal(
            "tool.write",
            {
                "room": card.origin,
                "server": card.shown.server_name,
                "tool": card.shown.tool_name,
                "resource": card.shown.target_id,
                "outcome": "done" if done else "refused",
                "code": code,
                "correlation_id": cid,
            },
        )
        if not done:
            # The target system's refusal as a fixed text of the catalogue (ASS-30-A3).
            return [(card.room, Said(message(code or "ASSIST-TOOLS-FAILED", self.lang)))]
        lines = [(card.room, Said(self._t(DONE, action=card.shown.action, reference=cid)))]
        if card.origin != card.room:
            # The room learns who acted, never on what (ASS-30-A5).
            lines.append((card.origin, Said(self._t(DONE_IN_ROOM, name=self.name))))
        return lines
