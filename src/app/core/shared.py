"""State that the pages of assist-api and the turns of assist-core share (ADR 0019).

- Settings of a person: the page writes them, every turn reads them (FA-77).
- Reads of sources and actions done in a turn: the transparency page shows
  them (FA-76). In the database they are entries of the governance chain,
  without content (SE-52).
- Memory entries: the turn stores what the person asked it to remember and
  reads them back; the personal area shows, corrects and deletes them
  (FA-50 to FA-54, ASS-08). A deletion removes the row for good.
- The journal of the personal area: what the person changed or deleted
  there, with the receipt and without content (ADR 0043).
- Source marks: the ids of the non-public sources each turn showed, so the
  label of a later entry follows the earlier lines sent along (ADR 0042).
- Retention: the run deletes due entries with reason "expiry"; a deactivated
  account is erased after the set period with a proof of counts only.
- The log of memory operations: each operation on an entry writes one line
  into the person's log and one audit row into the outbox, together with the
  operation itself (`app.core.memory_log`, ADR 0051).

`MemoryShared` keeps everything in the process, for tests and the stand-in;
`app.db.shared.DbShared` keeps it in assist-db.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from papaia_kit.audit.outbox import prepare_row

from app.core.memory import (
    ACTIVE,
    BLOCKED,
    DELETED,
    SOURCE,
    MemoryEntry,
    SourceRef,
    by_hand_entry,
)
from app.core.memory_log import LOG_MAX, LogLine, Note
from app.core.memory_store import Deletion
from app.core.retention import MemoryPolicy

# The most recent turns of a room whose source marks are kept.
MARKS_KEPT = 50

READ = "source.read"
ACTION = "action.done"
# Entries of the personal area in the governance chain: counts and ids, never content.
ME_ACTIONS = ("memory.created", "memory.changed", "memory.deleted", "data.erased")

# Every table the erasure of a leaver empties, in the order of the proof
# (`assist.person_erase`, ADR 0042): one count each, zeros included.
ERASED_TABLES = (
    "memory_log",
    "memory_entry_owners",
    "memory_entries",
    "memory_source_marks",
    "web_chat_lines",
    "web_chat_waiting",
    "flow_notices",
    "person_settings",
    "persons",
    "occasion_seen",
    "occasions",
    "reminder_deliveries",
    "timer_jobs",
    "reminders",
    "cases",
    "sealed_grants",
    "delegations",
    "grant_revocations",
    "tool_persons",
    "tool_off",
    "tool_usage",
    "stops",
    "room_notices",
    "room_reads",
    "room_memory",
    "room_reminders",
    "room_asks",
    "room_messages",
    "room_members",
    "rooms",
    "workflow_drafts",
    "room_mutes",
)


class Shared(Protocol):
    async def settings(self, person: str) -> dict[str, Any] | None: ...

    async def save_settings(self, person: str, body: dict[str, Any]) -> None: ...

    async def record(self, person: str, kind: str, facts: dict[str, str]) -> None: ...

    async def reads(self, person: str) -> list[dict[str, Any]]: ...

    async def actions(self, person: str) -> list[dict[str, str]]: ...

    async def memory(self, person: str) -> list[tuple[int, MemoryEntry]]: ...

    # With a note, the log line and the audit row are written in the same
    # transaction as the change (ADR 0051).
    async def remember(self, entry: MemoryEntry, note: Note | None = None) -> int: ...

    async def note(self, entry: MemoryEntry, written: Note | None = None) -> int:
        """Store an entry the person wrote herself (`memory.by_hand`), like `assist.memory_note`.

        Only the text, the kind, the room of origin and the expiry are taken;
        the entry is personal, confirmed and active, whatever else it holds.
        `written` is its log line and audit row, in the same transaction (ADR 0051).
        """
        ...

    async def forget(self, person: str, entry_id: int, note: Note | None = None) -> None: ...

    async def forget_all(self, person: str, note: Note | None = None) -> int: ...

    async def correct(
        self, person: str, entry_id: int, expected: str, content: str, note: Note | None = None
    ) -> bool:
        """Replace the content if it is still `expected`; False when it was changed meanwhile."""
        ...

    async def log_memory(self, person: str, notes: list[Note]) -> None:
        """Operations without a change of the entries: use in a step, export."""
        ...

    async def memory_refused(self, person: str, note: Note) -> None:
        """`person` named an entry id that is not hers: the owner's log gets the attempt."""
        ...

    async def memory_log(self, person: str, *, limit: int = LOG_MAX) -> list[LogLine]:
        """The person's own log, newest first."""
        ...

    async def journal(self, person: str, action: str, facts: dict[str, str]) -> None: ...

    async def block_memory(self, person: str, entry_id: int) -> bool:
        """Block an active `quelle` entry whose source the person may no longer see (ASS-07).

        True when it was blocked now; an entry of another person, with another
        label or already blocked is left as it is.
        """
        ...

    async def mark_sources(self, person: str, room: str, refs: tuple[SourceRef, ...]) -> None: ...

    async def recent_sources(self, person: str, room: str, *, turns: int) -> list[SourceRef]: ...

    async def clear_sources(self, person: str, room: str) -> None:
        """Forget which sources the turns of `room` showed: its lines are deleted (ADR 0042)."""
        ...

    async def expire_memory(self, person: str, *, now: float, max_days: int) -> int: ...

    async def deactivated(self, person: str) -> int | None: ...

    async def erase_person(
        self, person: str, *, now: float, after_days: int
    ) -> dict[str, int] | None:
        """Erase a leaver once: counts per table, or None if erased before."""
        ...


def _line(note: Note) -> LogLine:
    return LogLine(
        note.at,
        note.operation,
        note.entry,
        note.count,
        note.role or None,
        note.operation_id,
        note.correlation_id,
    )


def subject_ref(person: str) -> str:
    """The person in an erasure proof: a digest, never the id itself.

    Linkable on purpose: the operator holds the ids and proves the erasure
    per person. It is not anonymous (ADR 0042).
    """
    return hashlib.sha256(person.encode()).hexdigest()


@dataclass
class MemoryShared:
    _settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    _journal: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    _memory: dict[int, MemoryEntry] = field(default_factory=dict)
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1))
    _marks: list[tuple[str, str, tuple[SourceRef, ...]]] = field(default_factory=list)
    _left: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    _erased: set[str] = field(default_factory=set)
    erased_for: list[tuple[str, str, str, int]] = field(default_factory=list)
    deletions: list[Deletion] = field(default_factory=list)
    me_journal: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    proofs: list[dict[str, Any]] = field(default_factory=list)
    # The person's log lines and the audit outbox, as assist-db keeps them.
    log: list[tuple[str, LogLine]] = field(default_factory=list)
    outbox: list[dict[str, Any]] = field(default_factory=list)

    async def settings(self, person: str) -> dict[str, Any] | None:
        body = self._settings.get(person)
        return None if body is None else {**body, "levels": dict(body.get("levels", {}))}

    async def save_settings(self, person: str, body: dict[str, Any]) -> None:
        self._settings[person] = {**body, "levels": dict(body.get("levels", {}))}

    async def record(self, person: str, kind: str, facts: dict[str, str]) -> None:
        if kind not in (READ, ACTION):
            raise ValueError(kind)
        self._journal.append((person, kind, dict(facts)))

    async def reads(self, person: str) -> list[dict[str, Any]]:
        days: dict[str, set[str]] = {}
        for p, kind, facts in self._journal:
            if p == person and kind == READ:
                days.setdefault(facts["day"], set()).add(facts["source"])
        return [{"day": d, "sources": sorted(s)} for d, s in sorted(days.items())]

    async def actions(self, person: str) -> list[dict[str, str]]:
        return [
            {"seq": str(i), **facts}
            for i, (p, kind, facts) in enumerate(self._journal)
            if p == person and kind == ACTION
        ]

    async def memory(self, person: str) -> list[tuple[int, MemoryEntry]]:
        return [(i, e) for i, e in self._memory.items() if e.owner == person]

    async def owners(self) -> frozenset[str]:
        """Persons with a memory entry: the candidates of a journal line after a restore."""
        return frozenset(e.owner for e in self._memory.values())

    def _note(self, person: str, note: Note) -> None:
        """Like the outbox writer: the row is checked before anything is kept."""
        row = prepare_row(note.event, len(self.outbox) + 1)[1]
        self.outbox.append(dict(json.loads(row)))
        self.log.append((person, _line(note)))

    async def remember(self, entry: MemoryEntry, note: Note | None = None) -> int:
        eid = next(self._ids)
        if note is not None:
            self._note(entry.owner, note.completed(entry=str(eid)))
        self._memory[eid] = replace(entry)
        return eid

    async def note(self, entry: MemoryEntry, written: Note | None = None) -> int:
        return await self.remember(by_hand_entry(entry), written)

    async def forget(self, person: str, entry_id: int, note: Note | None = None) -> None:
        e = self._memory.get(entry_id)
        if e is None or e.owner != person:
            raise KeyError(entry_id)
        if note is not None:
            self._note(person, note)
        del self._memory[entry_id]
        self.deletions.append(Deletion(entry_id, person))

    async def forget_all(self, person: str, note: Note | None = None) -> int:
        mine = [i for i, e in self._memory.items() if e.owner == person]
        if note is not None:
            self._note(person, note.completed(count=len(mine)))
        for i in mine:
            del self._memory[i]
            self.deletions.append(Deletion(i, person))
        return len(mine)

    async def correct(
        self, person: str, entry_id: int, expected: str, content: str, note: Note | None = None
    ) -> bool:
        e = self._memory.get(entry_id)
        if e is None or e.owner != person or e.content != expected or e.state == DELETED:
            return False
        if note is not None:
            self._note(person, note)
        # Like `memory_correct`: origin, label, purpose and expiry stay.
        self._memory[entry_id] = replace(e, content=content, confirmed=True)
        return True

    async def log_memory(self, person: str, notes: list[Note]) -> None:
        for note in notes:
            self._note(person, note)

    async def memory_refused(self, person: str, note: Note) -> None:
        # The row always; the line only in the log of another person's entry.
        e = self._memory.get(int(note.entry)) if note.entry.isdigit() else None
        if e is not None and e.owner != person:
            self._note(e.owner, note)
            return
        row = prepare_row(note.event, len(self.outbox) + 1)[1]
        self.outbox.append(dict(json.loads(row)))

    async def memory_log(self, person: str, *, limit: int = LOG_MAX) -> list[LogLine]:
        return [line for p, line in reversed(self.log) if p == person][:limit]

    async def journal(self, person: str, action: str, facts: dict[str, str]) -> None:
        if action not in ME_ACTIONS:
            raise ValueError(action)
        self.me_journal.append((person, action, dict(facts)))

    async def block_memory(self, person: str, entry_id: int) -> bool:
        e = self._memory.get(entry_id)
        if e is None or e.owner != person or e.state != ACTIVE or e.label != SOURCE:
            return False
        self._memory[entry_id] = replace(e, state=BLOCKED)
        return True

    async def mark_sources(self, person: str, room: str, refs: tuple[SourceRef, ...]) -> None:
        self._marks.append((person, room, refs))
        mine = [i for i, (p, r, _) in enumerate(self._marks) if (p, r) == (person, room)]
        for i in reversed(mine[:-MARKS_KEPT]):
            del self._marks[i]

    async def recent_sources(self, person: str, room: str, *, turns: int) -> list[SourceRef]:
        if turns <= 0:
            return []
        mine = [refs for p, r, refs in self._marks if (p, r) == (person, room)][-turns:]
        return list(dict.fromkeys(ref for refs in mine for ref in refs))

    async def clear_sources(self, person: str, room: str) -> None:
        self._marks = [m for m in self._marks if m[:2] != (person, room)]

    async def expire_memory(self, person: str, *, now: float, max_days: int) -> int:
        policy = MemoryPolicy(max_days)
        due = [i for i, e in self._memory.items() if e.owner == person and policy.due(e, now=now)]
        for i in due:
            del self._memory[i]
            self.deletions.append(Deletion(i, person, "expiry"))
        return len(due)

    async def deactivate(self, person: str, at: int, *, channel: str, assistant: str) -> None:
        """The account was deactivated (the operator's step on assist-db).

        The operator records the person's channel principal and assistant: the
        erasure keys cases, drafts and mutes by them, never by its caller.
        """
        self._left.setdefault(person, (at, channel, assistant))

    async def deactivated(self, person: str) -> int | None:
        left = self._left.get(person)
        return None if left is None else left[0]

    async def erase_person(
        self, person: str, *, now: float, after_days: int
    ) -> dict[str, int] | None:
        if person not in self._left:
            raise PermissionError("only a deactivated account is erased")
        if person in self._erased:
            return None
        at, channel, assistant = self._left[person]
        if at + after_days * 86400 > now:
            raise PermissionError("the leaver period has not passed")
        self.erased_for.append((person, channel, assistant, after_days))
        mine = [i for i, e in self._memory.items() if e.owner == person]
        for i in mine:
            del self._memory[i]
            self.deletions.append(Deletion(i, person, "leaver"))
        logged = [x for x in self.log if x[0] == person]
        self.log = [x for x in self.log if x[0] != person]
        marks = [m for m in self._marks if m[0] == person]
        self._marks = [m for m in self._marks if m[0] != person]
        settings = 1 if self._settings.pop(person, None) is not None else 0
        counts = dict.fromkeys(ERASED_TABLES, 0) | {
            "memory_log": len(logged),
            "memory_entry_owners": len(mine),
            "memory_entries": len(mine),
            "memory_source_marks": len(marks),
            "person_settings": settings,
        }
        self._erased.add(person)
        self.proofs.append(
            {
                "subject_ref": subject_ref(person),
                "reason": "leaver",
                "at": int(now),
                "counts": counts,
            }
        )
        return counts
