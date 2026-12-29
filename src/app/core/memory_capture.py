"""Remembering from the conversation behind a card (F-ASS-08, d&a 2.2; ASS-05, ASS-12; ADR 0049).

The planner may call `merken` with the text the person wants remembered, and,
where the organisation switched suggestions on and the person's mode is
`ask`, `merkvorschlag` with a text it thinks worth keeping. Neither call
stores anything: the code checks the text and shows a card. Only the person's
answer to the card stores the entry; after that the card offers "Ändern" and,
for `UNDO_S` seconds, "Rückgängig".

The checks run in the code, never in the model: the call holds exactly one
text of at most `TEXT_MAX` characters; a blocked topic (list and second check)
and a sentence taken from what was read in this turn give the fixed notice
that nothing was saved, and no card. Owner, origin and label are set by the
code when the entry is stored (ADR 0042).

Cards wait in this process only, one per room, for `LIFETIME_S` seconds. Any
other message drops a card, so nothing is stored by an answer the person did
not give to it. The answers are fixed words in German and English, so every
channel works: the chat window offers them as buttons.
"""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

from papaia_kit.correlation import new_correlation_id

from app.auth.audit import AuditLog
from app.core import memory_log
from app.core.memory import (
    ACTIVE,
    DELETED,
    PERSONAL,
    ROOM,
    SOURCE,
    LearningMode,
    MemoryEntry,
    MemoryEntryError,
    SourceRef,
    Statement,
    blocked_topic,
    is_resource,
    label_for,
    learn,
)
from app.core.retention import MemoryPolicy
from app.core.shared import Shared
from app.errors import message
from app.i18n.catalog import translate
from app.states import TOPIC_BLOCKED

REMEMBER = "merken"
SUGGEST = "merkvorschlag"
# Looking at and deleting the person's own entries from the conversation (ASS-08-A5).
LIST = "gedaechtnis_zeigen"
FORGET = "eintrag_loeschen"
TOOLS = (REMEMBER, SUGGEST, LIST, FORGET)
TEXT_MAX = 2000
TARGET_MAX = 200
LIFETIME_S = 600
UNDO_S = 15
# Words in a row that, found in what was read, mark a text as taken from it.
OVERLAP_WORDS = 5

# Codes of the card lines; the chat window draws them as cards.
CARD_PROPOSED = "ASSIST-MEMORY-CARD-PROPOSED"
CARD_SUGGESTED = "ASSIST-MEMORY-CARD-SUGGESTED"
CARD_SAVED = "ASSIST-MEMORY-CARD-SAVED"
CARD_DELETE = "ASSIST-MEMORY-CARD-DELETE"
CARD_CODES = (CARD_PROPOSED, CARD_SUGGESTED, CARD_SAVED, CARD_DELETE)
# Labels of a card alone, never of an entry: what the rights label means for the use.
# An entry with a reference to a call is not used (ADR 0046 point 6); a locked one no more.
UNCHECKED, LOCKED = "quelle-ungeprueft", "quelle-gesperrt"
UNUSED = (UNCHECKED, LOCKED)
# The labels a card may name; `oeffentlich` is never set by the code.
CARD_LABELS = (PERSONAL, SOURCE, ROOM, *UNUSED)

PROPOSED = (
    'Remember? "{text}" Applies: {label}. Answer "Save", "Discard" or "Change:" followed by'
    " the new text."
)
SUGGESTED = 'Shall I remember this? "{text}" Answer "Yes" or "No".'
SAVED = (
    'Remembered. You find it in My area under \'Memory\'. "{text}" Answer "Undo" within'
    ' 15 seconds or "Change:" followed by the new text.'
)
# For an entry that is not used, `label` is a sentence of its own.
PROPOSED_UNUSED = (
    'Remember? "{text}" {label} Answer "Save", "Discard" or "Change:" followed by the new text.'
)
SUGGESTED_UNUSED = 'Shall I remember this? "{text}" {label} Answer "Yes" or "No".'
DELETE_UNUSED = 'Delete this entry? "{text}" {label} Answer "Delete" or "Keep it".'
SAVED_UNUSED = (
    "Saved, but not used. You find it in My area under 'Memory'. \"{text}\" {label}"
    ' Answer "Undo" within 15 seconds or "Change:" followed by the new text.'
)
LABEL_TEXT = {
    PERSONAL: "Only for you",
    SOURCE: "Only while you may see the source",
    ROOM: "For everyone in the room",
    UNCHECKED: (
        "Assistant does not use this entry, because it cannot check the source of an earlier"
        " answer. Save it with the button 'Remember' instead, then it is used."
    ),
    LOCKED: "No longer used, because you may no longer see the source.",
}
LOCKED_ENTRY = "Locked entry of {date}"
DELETE_CARD = 'Delete this entry? "{text}" Answer "Delete" or "Keep it".'
FORGOTTEN = "Deleted. The entry is gone."
KEPT = "Kept. Nothing was deleted."
LISTED = "Your memory entries:"
LISTED_NONE = "There are no memory entries I use for you here."
LISTED_MORE = (
    "{count} further entries are not shown here, for example entries with a source."
    " You find all of them in My area under 'Memory'."
)
NO_MATCH = "No entry of yours matches. You find all of them in My area under 'Memory'."
MANY_MATCH = "More than one entry matches. Please name the entry more precisely."
DISCARDED = "Discarded. Nothing was saved."
UNDONE = "Undone. The entry is deleted."
TOO_LATE = "This can no longer be undone here. You can delete the entry in My area under 'Memory'."
CHANGE_FAILED = "The entry was changed or deleted meanwhile. Please look in My area under 'Memory'."
NOT_SAVED_TOPIC = (
    "This concerns {topic}, and Assistant remembers nothing about it. Nothing was saved."
    " Note it outside Assistant if you want to keep it."
)
NOT_SAVED_READ = (
    "This comes from what Assistant read, not from you, so Assistant does not remember it."
    " Nothing was saved."
)
NOT_SAVED_LENGTH = "Please give the text in 1 to 2000 characters. Nothing was saved."
TOPICS = {
    "health": "health",
    "religion": "religion",
    "origin": "origin",
    "union": "union membership",
    "private_life": "private life",
}
SOME_TOPIC = "a protected topic"

_DESCRIPTION = {
    REMEMBER: (
        "Call this when the person asks you to remember something for later, in any wording."
        " Give the core content in one short sentence in the person's words. Nothing is"
        " stored until the person confirms a card."
    ),
    SUGGEST: (
        "Call this only to suggest remembering something the person said about how they work."
        " Nothing is stored unless the person says yes."
    ),
    LIST: "Call this when the person asks what you remember about them. Pass no arguments.",
    FORGET: (
        "Call this when the person asks you to delete or forget one of their memory entries."
        " Pass a word of the entry's text as 'ziel'. Nothing is deleted until the person"
        " confirms a card."
    ),
}
_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"text": {"type": "string", "minLength": 1, "maxLength": TEXT_MAX}},
    "required": ["text"],
    "additionalProperties": False,
}

_SCHEMAS: dict[str, dict[str, Any]] = {
    REMEMBER: _SCHEMA,
    SUGGEST: _SCHEMA,
    LIST: {"type": "object", "properties": {}, "additionalProperties": False},
    FORGET: {
        "type": "object",
        "properties": {"ziel": {"type": "string", "minLength": 1, "maxLength": TARGET_MAX}},
        "required": ["ziel"],
        "additionalProperties": False,
    },
}

Kind = Literal["proposed", "suggested", "saved", "delete"]
Journal = Callable[[str, dict[str, Any]], None]

_SAVE = frozenset({"speichern", "save", "ja", "yes"})
_DISCARD = frozenset({"verwerfen", "discard", "nein", "no"})
_UNDO = frozenset({"rückgängig", "rueckgaengig", "undo"})
_DELETE = frozenset({"löschen", "loeschen", "delete"})
_KEEP = frozenset({"behalten", "keep it", "keep"})
_CHANGE = re.compile(r"^\s*(?:ändern|aendern|change)\s*:\s*(.+?)\s*$", re.IGNORECASE | re.DOTALL)
_WORD = re.compile(r"[\wäöüß]+", re.IGNORECASE)


def tool(name: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": _DESCRIPTION[name],
            "parameters": _SCHEMAS[name],
        },
    }


def _clean(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    text = " ".join(raw.split())
    if not 0 < len(text) <= TEXT_MAX:
        return None
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn") for c in text):
        return None
    return text


def text_of(args: object) -> str | None:
    """The text of a call: exactly `{"text": <1 to 2000 characters>}`, else None."""
    if not isinstance(args, Mapping) or set(args) != {"text"}:
        return None
    return _clean(args["text"])


def _words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def from_content(text: str, seen: list[str]) -> bool:
    """Whether `text` was taken from what the planner was given in this turn (ASS-05-A5).

    Compared word by word, ignoring case, spacing and punctuation: the whole
    text, or `OVERLAP_WORDS` words in a row of it, found in a result.
    """
    words = _words(text)
    if len(words) < 3:  # noqa: PLR2004 - two words say nothing about where they came from
        return False
    read = []
    for raw in seen:
        try:
            read += [_words(s) for s in _strings(json.loads(raw))]
        except ValueError:
            read.append(_words(raw))
    n = min(len(words), OVERLAP_WORDS)
    grams = {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}
    return any(any(tuple(r[i : i + n]) in grams for i in range(len(r) - n + 1)) for r in read)


def card_label(refs: tuple[SourceRef, ...], room: str) -> str:
    """What a card in a direct conversation says of an entry with these sources."""
    if not all(map(is_resource, refs)):
        return UNCHECKED
    return label_for(refs, room=room, room_is_group=False).label


def reply_of(text: str) -> tuple[str, str | None] | None:
    """The answer to a card: save, discard, undo, delete, keep or change with the new text."""
    m = _CHANGE.match(text)
    if m:
        return "change", m.group(1)
    word = text.strip().strip(".!").strip().casefold()
    answers = (
        ("save", _SAVE),
        ("discard", _DISCARD),
        ("undo", _UNDO),
        ("delete", _DELETE),
        ("keep", _KEEP),
    )
    for action, words in answers:
        if word in words:
            return action, None
    return None


@dataclass(frozen=True)
class Said:
    """What the person is shown: a plain line, or a card with its code and content."""

    text: str
    code: str = ""
    card: str = ""
    label: str = ""
    # The values of the code's placeholders (ASS-46-A3): the blocked topic.
    params: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Card:
    kind: Kind
    text: str
    room: str
    message_id: str
    origin_at: int
    shown_at: float
    label: str = PERSONAL
    entry_id: int | None = None
    # Sources in the context when the text was proposed. They stay with the card, also
    # when the conversation that showed them is deleted before the answer (ADR 0042).
    refs: tuple[SourceRef, ...] = ()


@dataclass
class PendingCards:
    """Cards waiting for the person's answer, per room (only in this process)."""

    open: dict[str, Card] = field(default_factory=dict)


@dataclass
class Capture:
    """The memory side of one turn of the person (built by the runtime per turn)."""

    shared: Shared
    person: str
    lang: str
    pending: PendingCards
    journal: Journal
    clock: Callable[[], float]
    # Sources this turn and the recent turns of the room showed (ADR 0042).
    sources: Callable[[str], Awaitable[list[SourceRef]]]
    second_check: Callable[[str], Awaitable[bool]] | None
    others: tuple[str, ...] = ()
    policy: MemoryPolicy = field(default_factory=MemoryPolicy)
    audit: AuditLog | None = None
    suggestions: bool = False
    # The entries this turn uses: the only texts a listing in the conversation
    # shows, as they reach the model anyway (ASS-08-A5, ASS-11-A2).
    used: tuple[tuple[int, MemoryEntry], ...] = ()
    # Writes the line of the erasure journal before an entry is deleted (ADR 0048).
    erase: Callable[[int], Awaitable[None]] | None = None

    def _t(self, source: str, **values: str) -> str:
        return translate(source, self.lang).format(**values)

    async def mode(self) -> LearningMode:
        stored = await self.shared.settings(self.person) or {}
        return LearningMode(stored.get("learning_mode", "ask"))

    async def offered(self) -> list[dict[str, Any]]:
        """The tools of this turn: `merken`, and `merkvorschlag` only if switched on and `ask`.

        Looking at and deleting the person's own entries is always offered.
        """
        own = [tool(LIST), tool(FORGET)]
        if self.suggestions and await self.mode() is LearningMode.ASK:
            return [tool(REMEMBER), tool(SUGGEST), *own]
        return [tool(REMEMBER), *own]

    async def call(
        self, name: str, args: object, *, room: str, message_id: str, seen: list[str]
    ) -> tuple[dict[str, Any], Said | None]:
        """The planner's call: what the planner is told, and what the person sees."""
        if name == LIST:
            return await self._list(args)
        if name == FORGET:
            return await self._forget(args, room=room, message_id=message_id)
        text = text_of(args)
        if text is None:
            self.journal("memory.call_invalid", {})
            return {"outcome": "deny", "code": "ASSIST-MEMORY-INVALID"}, None
        mode = await self.mode()
        if name == SUGGEST and not (self.suggestions and mode is LearningMode.ASK):
            return {"outcome": "deny", "code": "ASSIST-MEMORY-SUGGEST-OFF"}, None
        if mode is LearningMode.OFF:
            return self._deny("ASSIST-MEMORY-OFF", message("ASSIST-MEMORY-OFF", self.lang))
        refused = await self._screen(text)
        if refused is not None:
            return {"outcome": "deny", "code": refused[0]}, refused[1]
        if from_content(text, seen):
            return self._deny("ASSIST-MEMORY-FROM-CONTENT", self._t(NOT_SAVED_READ))
        kind: Kind = "suggested" if name == SUGGEST else "proposed"
        refs = await self._seen(room)
        now = self.clock()
        self.pending.open[room] = Card(
            kind, text, room, message_id, int(now), now, card_label(refs, room), refs=refs
        )
        self.journal("memory.card", {"kind": kind})
        return {"outcome": "card", "code": "ASSIST-MEMORY-CARD"}, self._card(
            self.pending.open[room]
        )

    async def _own(self) -> list[tuple[int, MemoryEntry]]:
        """The person's entries that are neither deleted nor past their expiry."""
        now = self.clock()
        return [
            (i, e)
            for i, e in await self.shared.memory(self.person)
            if e.state != DELETED and not self.policy.due(e, now=now)
        ]

    async def _list(self, args: object) -> tuple[dict[str, Any], Said | None]:
        """The person's entries in the conversation: the texts of those this turn uses.

        The planner hears only the count: the list is for the person. An entry
        this turn does not use (one with a source, a blocked one, all of them
        with memory off) is counted, never shown, so the line kept in the
        conversation carries no text the model would not get anyway.
        """
        if not isinstance(args, Mapping) or args:
            return {"outcome": "deny", "code": "ASSIST-MEMORY-INVALID"}, None
        own = await self._own()
        shown = [(i, e) for i, e in self.used if any(i == j for j, _ in own)]
        lines = [self._t(LISTED), *(f"- {e.content}" for _, e in shown)] if shown else []
        if not shown:
            lines.append(self._t(LISTED_NONE))
        if len(own) > len(shown):
            lines.append(self._t(LISTED_MORE, count=str(len(own) - len(shown))))
        self.journal("memory.listed", {"count": len(own)})
        return {"outcome": "listed", "code": "ASSIST-MEMORY-LISTED", "count": len(own)}, Said(
            "\n".join(lines)
        )

    async def _forget(
        self, args: object, *, room: str, message_id: str
    ) -> tuple[dict[str, Any], Said | None]:
        """The planner's wish to delete an entry: a card, never a deletion (ASS-08-A5)."""
        if not isinstance(args, Mapping) or set(args) != {"ziel"}:
            return {"outcome": "deny", "code": "ASSIST-MEMORY-INVALID"}, None
        target = _clean(args["ziel"])
        if target is None or len(target) > TARGET_MAX:
            return {"outcome": "deny", "code": "ASSIST-MEMORY-INVALID"}, None
        wanted = target.casefold()
        found = [
            (i, e)
            for i, e in await self._own()
            if e.label in CARD_LABELS and wanted in e.content.casefold()
        ]
        if not found:
            return self._deny("ASSIST-MEMORY-NO-MATCH", self._t(NO_MATCH))
        if len(found) > 1:
            return self._deny("ASSIST-MEMORY-MANY", self._t(MANY_MATCH))
        [(eid, e)] = found
        now = self.clock()
        text, label = e.content, e.label
        if e.state != ACTIVE:
            # The text of a locked entry comes from a source she may no longer see.
            day = datetime.fromtimestamp(e.created_at or e.origin_at, UTC)
            shown = day.strftime("%d.%m.%Y" if self.lang == "de" else "%Y-%m-%d")
            text, label = self._t(LOCKED_ENTRY, date=shown), LOCKED
        elif not all(map(is_resource, e.source_refs)):
            label = UNCHECKED
        card = Card("delete", text, room, message_id, int(now), now, label, eid)
        self.pending.open[room] = card
        self.journal("memory.card", {"kind": "delete"})
        return {"outcome": "card", "code": "ASSIST-MEMORY-CARD"}, self._card(card)

    async def _delete(self, card: Card, action: str) -> Said | None:
        """The answer to the card of a deletion: only "Löschen" deletes."""
        assert card.entry_id is not None  # noqa: S101 - a delete card names its entry
        if action == "keep":
            self.journal("memory.kept", {})
            return Said(self._t(KEPT))
        if action != "delete":
            self.journal("memory.card_dropped", {"kind": card.kind})
            return None
        try:
            await self._erased(card.entry_id, memory_log.DELETED)
        except KeyError:
            return Said(self._t(CHANGE_FAILED))
        self._audit("memory_delete", "delete")
        self.journal("memory.deleted", {})
        return Said(self._t(FORGOTTEN))

    def _note(self, operation: str, entry_id: int) -> memory_log.Note:
        return memory_log.by_service(
            operation,
            person=self.person,
            service="assist-core",
            correlation_id=new_correlation_id(),
            at=self.clock(),
            entry=str(entry_id),
        )

    async def _erased(self, entry_id: int, operation: str) -> None:
        """Delete an entry of the person; KeyError when it is gone already.

        First its line in the erasure journal, so no restore brings it back
        (ADR 0048): without the line nothing is deleted.
        """
        if self.erase is not None:
            await self.erase(entry_id)
        await self.shared.forget(self.person, entry_id, self._note(operation, entry_id))

    async def fixed(self, text: str, *, room: str, message_id: str) -> Said:
        """A fixed phrase of remembering (ASS-47-A1): the same card, without the model.

        The text after the phrase is the proposal; the checks and the label are
        those of the planner's call. It is the person's own message, so nothing
        of it was read in this turn.
        """
        _, said = await self.call(
            REMEMBER, {"text": text}, room=room, message_id=message_id, seen=[]
        )
        return said if said is not None else Said(self._t(NOT_SAVED_LENGTH))

    def _deny(self, code: str, text: str) -> tuple[dict[str, Any], Said]:
        self.journal("memory.not_saved", {"code": code})
        return {"outcome": "deny", "code": code}, Said(text)

    async def _screen(self, text: str) -> tuple[str, Said] | None:
        """A blocked topic or another person: the code and the fixed notice; None if clear.

        A blocked topic is a message of the conversation (ASS-46-A3): the window
        shows its code with the topic's name from the fixed list, never the text.
        """
        topic = blocked_topic(text)
        if topic is None and self.second_check is not None:
            try:
                flagged = await self.second_check(text)
            except Exception:  # noqa: BLE001 - a failing check keeps the text out (ADR 0010)
                flagged = True
            topic = "" if flagged else None
        if topic is not None:
            self.journal("memory.not_saved", {"code": "ASSIST-MEMORY-BLOCKED-TOPIC"})
            name = self._t(TOPICS[topic]) if topic in TOPICS else self._t(SOME_TOPIC)
            said = Said(self._t(NOT_SAVED_TOPIC, topic=name), TOPIC_BLOCKED, params={"topic": name})
            return "ASSIST-MEMORY-BLOCKED-TOPIC", said
        for other in self.others:
            if re.search(r"(?<!\w)" + re.escape(other) + r"(?!\w)", text, re.IGNORECASE):
                self.journal("memory.not_saved", {"code": "ASSIST-MEMORY-OTHER-PERSON"})
                return "ASSIST-MEMORY-OTHER-PERSON", Said(
                    message("ASSIST-MEMORY-OTHER-PERSON", self.lang)
                )
        return None

    async def _seen(self, room: str, known: tuple[SourceRef, ...] = ()) -> tuple[SourceRef, ...]:
        """The sources of a text: those it was proposed with and those shown until now."""
        return tuple(dict.fromkeys([*known, *await self.sources(room)]))

    def _card(self, card: Card) -> Said:
        code = {
            "proposed": CARD_PROPOSED,
            "suggested": CARD_SUGGESTED,
            "saved": CARD_SAVED,
            "delete": CARD_DELETE,
        }
        unused = card.label in UNUSED
        template = {
            "proposed": PROPOSED_UNUSED if unused else PROPOSED,
            "suggested": SUGGESTED_UNUSED if unused else SUGGESTED,
            "saved": SAVED_UNUSED if unused else SAVED,
            "delete": DELETE_UNUSED if unused else DELETE_CARD,
        }[card.kind]
        label = self._t(LABEL_TEXT[card.label])
        return Said(
            self._t(template, text=card.text, label=label),
            code[card.kind],
            card.text,
            card.label,
        )

    async def reply(self, text: str, *, room: str) -> Said | None:
        """The answer to the card waiting in `room`, or None when the message is not one."""
        card = self.pending.open.pop(room, None)
        if card is None:
            return None
        now = self.clock()
        answer = reply_of(text)
        if now - card.shown_at > LIFETIME_S or answer is None:
            # Anything else drops the card; the message goes its usual way.
            self.journal("memory.card_dropped", {"kind": card.kind})
            return None
        action, new = answer
        if card.kind == "delete":
            return await self._delete(card, action)
        if card.kind == "saved":
            return await self._after_save(card, action, new, now)
        if action == "save":
            return await self._save(card, now)
        if action == "discard":
            self.journal("memory.discarded", {"kind": card.kind})
            return Said(self._t(DISCARDED))
        if action == "change" and card.kind == "proposed":
            return await self._changed(card, new or "", now)
        self.journal("memory.card_dropped", {"kind": card.kind})
        return None

    async def _changed(self, card: Card, raw: str, now: float) -> Said:
        text = _clean(raw)
        if text is None:
            return Said(self._t(NOT_SAVED_LENGTH))
        refused = await self._screen(text)
        if refused is not None:
            return refused[1]
        refs = await self._seen(card.room, card.refs)
        label = card_label(refs, card.room)
        changed = replace(card, text=text, shown_at=now, label=label, refs=refs)
        self.pending.open[card.room] = changed
        return self._card(changed)

    async def _save(self, card: Card, now: float) -> Said:
        if await self.mode() is LearningMode.OFF:
            return Said(message("ASSIST-MEMORY-OFF", self.lang))
        stmt = Statement(card.text, "principal", card.room, card.message_id, card.origin_at)
        refs = await self._seen(card.room, card.refs)
        try:
            out = learn(
                stmt,
                owner=self.person,
                mode=LearningMode.ASK,
                known_persons=self.others,
                sources=refs,
                policy=self.policy,
            )
        except MemoryEntryError as exc:
            return Said(message(exc.code, self.lang))
        if out.entry is None:
            return Said(self._t(NOT_SAVED_TOPIC, topic=self._t(SOME_TOPIC)))
        # The person's answer to the card is the confirmation (ASS-05).
        entry = replace(out.entry, confirmed=True, derived=False)
        # The stored entry is a line in the person's log (ASS-10-A3, ADR 0051).
        created = memory_log.by_service(
            memory_log.CREATED,
            person=self.person,
            service="assist-core",
            correlation_id=new_correlation_id(),
            at=self.clock(),
        )
        eid = await self.shared.remember(entry, created)
        self._audit("memory_create", "write")
        self.journal("memory.saved", {"kind": card.kind})
        label = card_label(refs, card.room)
        saved = replace(card, kind="saved", shown_at=now, entry_id=eid, label=label, refs=refs)
        self.pending.open[card.room] = saved
        return self._card(saved)

    async def _after_save(
        self, card: Card, action: str, new: str | None, now: float
    ) -> Said | None:
        assert card.entry_id is not None  # noqa: S101 - a saved card names its entry
        if action == "undo":
            if now - card.shown_at > UNDO_S:
                self.pending.open[card.room] = card
                return Said(self._t(TOO_LATE))
            try:
                await self._erased(card.entry_id, memory_log.UNDONE)
            except KeyError:
                return Said(self._t(CHANGE_FAILED))
            self._audit("memory_undo", "delete")
            self.journal("memory.undone", {})
            return Said(self._t(UNDONE))
        if action != "change":
            self.journal("memory.card_dropped", {"kind": card.kind})
            return None
        text = _clean(new or "")
        if text is None:
            self.pending.open[card.room] = card
            return Said(self._t(NOT_SAVED_LENGTH))
        refused = await self._screen(text)
        if refused is not None:
            self.pending.open[card.room] = card
            return refused[1]
        changed_note = self._note(memory_log.CHANGED, card.entry_id)
        if not await self.shared.correct(self.person, card.entry_id, card.text, text, changed_note):
            return Said(self._t(CHANGE_FAILED))
        self._audit("memory_correct", "write")
        changed = replace(card, text=text)
        self.pending.open[card.room] = changed
        return self._card(changed)

    def _audit(self, operation: str, effect: str) -> None:
        """One row per write or delete, with a correlation id; never the content."""
        if self.audit is None:
            return
        self.audit.person_operation(
            sub=self.person,
            correlation_id=str(uuid.uuid4()),
            client="assist-core",
            operation=operation,
            effect=effect,
            objects=["memory_entries"],
            count=1,
            aud="assist-core",
        )
