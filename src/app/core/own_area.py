"""Rules of the own area (SE-24) and the journal with undo.

The own area is what only the person sees: flags, categories, moves into
folders the person designated, drafts. Nothing is deleted, nothing goes into
trash, archive or spam, nothing becomes visible to others. A step taken while
handling a mail may only affect that mail (T-24), so an attack mail can at
most get itself marked or moved. Every step is journalled with its inverse
for 30 days; rules derived from foreign content are never stored.

`MailboxState` is the state the adapters (IMAP, Graph) mirror; the adapters
translate each step into the protocol and are tested against stand-ins.
"""

from __future__ import annotations

import copy
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

JOURNAL_DAYS = 30
_DAY = 86400.0
_HOUR = 3600.0

KINDS = ("flag", "unflag", "category", "uncategory", "move", "draft", "undraft", "seen")
_FORBIDDEN_USE = {"\\Trash", "\\Archive", "\\Junk", "\\All", "\\Sent"}
_FORBIDDEN_NAME = re.compile(
    r"(?:^|/)(?:trash|papierkorb|gelöschte|deleted|archiv|archive|spam|junk|junk-e-mail)",
    re.IGNORECASE,
)


class OwnAreaError(PermissionError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Step:
    kind: str
    message: str
    folder: str = ""
    value: str = ""


@dataclass
class MailboxState:
    folders: set[str]
    special_use: dict[str, str]
    messages: dict[str, str]  # message id -> folder
    flags: dict[str, set[str]] = field(default_factory=dict)
    categories: dict[str, set[str]] = field(default_factory=dict)
    drafts: set[str] = field(default_factory=set)

    def snapshot(self) -> dict[str, object]:
        def clean(d: dict[str, set[str]]) -> dict[str, set[str]]:
            return {k: set(v) for k, v in d.items() if v}

        return {
            "messages": dict(self.messages),
            "flags": clean(self.flags),
            "categories": clean(self.categories),
            "drafts": set(self.drafts),
        }

    def apply(self, step: Step) -> Step:
        """Apply a step and return its inverse."""
        m = step.message
        if step.kind in ("flag", "seen"):
            name = "\\Flagged" if step.kind == "flag" else "\\Seen"
            had = name in self.flags.get(m, set())
            self.flags.setdefault(m, set()).add(name)
            return Step("noop", m) if had else Step(f"_unset{name}", m)
        if step.kind == "unflag":
            had = "\\Flagged" in self.flags.get(m, set())
            self.flags.get(m, set()).discard("\\Flagged")
            return Step("flag", m) if had else Step("noop", m)
        if step.kind == "_unset\\Flagged":
            self.flags.get(m, set()).discard("\\Flagged")
            return Step("flag", m)
        if step.kind == "_unset\\Seen":
            self.flags.get(m, set()).discard("\\Seen")
            return Step("seen", m)
        if step.kind == "category":
            had = step.value in self.categories.get(m, set())
            self.categories.setdefault(m, set()).add(step.value)
            return Step("noop", m) if had else Step("uncategory", m, value=step.value)
        if step.kind == "uncategory":
            self.categories.get(m, set()).discard(step.value)
            return Step("category", m, value=step.value)
        if step.kind in ("move", "_restore"):
            old = self.messages[m]
            self.messages[m] = step.folder
            return Step("_restore", m, folder=old)
        if step.kind == "draft":
            self.drafts.add(step.value)
            return Step("undraft", m, value=step.value)
        if step.kind == "undraft":
            self.drafts.discard(step.value)
            return Step("draft", m, value=step.value)
        if step.kind == "noop":
            return step
        raise OwnAreaError(f"unknown step {step.kind}", "ASSIST-OWN-AREA-KIND")


@dataclass(frozen=True)
class JournalEntry:
    at: float
    step: Step
    inverse: Step
    origin: str


@dataclass
class OwnArea:
    box: MailboxState
    designated: set[str]
    per_hour: int = 50
    clock: Callable[[], float] = time.time
    # Adapter that carries a checked step into the mailbox (IMAP, Graph);
    # it runs before the local state changes, so a failed effect changes nothing.
    effect: Callable[[Step], None] | None = None
    journal: list[JournalEntry] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)

    def _check(self, step: Step, origin: str) -> None:
        if step.kind == "delete":
            raise OwnAreaError("nothing is deleted in the own area", "ASSIST-OWN-AREA-DELETE")
        if step.kind not in KINDS:
            raise OwnAreaError("this step is visible to others", "ASSIST-OWN-AREA-KIND")
        if origin.startswith("mail:") and origin != f"mail:{step.message}":
            raise OwnAreaError("a mail may only affect itself", "ASSIST-OWN-AREA-SCOPE")
        if not origin.startswith(("mail:", "person")):
            raise OwnAreaError("unknown origin", "ASSIST-OWN-AREA-SCOPE")
        if step.message not in self.box.messages:
            raise OwnAreaError("no such message", "ASSIST-OWN-AREA-SCOPE")
        if step.kind == "move":
            f = step.folder
            if self.box.special_use.get(f) in _FORBIDDEN_USE or _FORBIDDEN_NAME.search(f):
                raise OwnAreaError("never into trash, archive or spam", "ASSIST-OWN-AREA-FOLDER")
            if f not in self.designated or f not in self.box.folders:
                raise OwnAreaError("folder not designated", "ASSIST-OWN-AREA-FOLDER")
        now = self.clock()
        recent = sum(1 for e in self.journal if e.at > now - _HOUR)
        if recent >= self.per_hour:
            raise OwnAreaError("hourly limit reached", "ASSIST-OWN-AREA-RATE")

    def _expire(self) -> None:
        horizon = self.clock() - JOURNAL_DAYS * _DAY
        self.journal = [e for e in self.journal if e.at >= horizon]

    def apply(self, step: Step, *, origin: str) -> None:
        self._expire()
        self._check(step, origin)
        if self.effect is not None:
            self.effect(step)
        inverse = self.box.apply(step)
        self.journal.append(JournalEntry(self.clock(), step, inverse, origin))

    def undo_since(self, since: float) -> int:
        self._expire()
        if since < self.clock() - JOURNAL_DAYS * _DAY:
            raise OwnAreaError("older than the journal", "ASSIST-OWN-AREA-UNDO-EXPIRED")
        undone = 0
        while self.journal and self.journal[-1].at >= since:
            entry = self.journal.pop()
            if self.effect is not None:
                self.effect(entry.inverse)
            self.box.apply(copy.copy(entry.inverse))
            undone += 1
        return undone

    def add_rule(self, rule: str, *, origin: str) -> None:
        if origin != "person":
            raise OwnAreaError(
                "rules from foreign content are not stored", "ASSIST-OWN-AREA-RULE-FOREIGN"
            )
        self.rules.append(rule)
