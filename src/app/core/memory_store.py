"""Memory store with insight (FA-52): view, change, delete, export, deletion log.

A deletion removes the entry from retrieval at once and is written to the
deletion log; after a restore from backup the log is applied again, so a
restored backup never brings back a deleted entry. The database repository
(`assist.memory_entries`, `assist.memory_deletions`) keeps this contract.
"""

from __future__ import annotations

import copy
import itertools
import json
from dataclasses import asdict, dataclass, replace

from app.core.memory import DELETED, MemoryEntry
from app.core.retention import MemoryPolicy


@dataclass(frozen=True)
class Deletion:
    entry_id: int
    owner: str
    reason: str = "person"  # person | expiry | leaver


class MemoryStore:
    def __init__(self, *, policy: MemoryPolicy | None = None) -> None:
        # The organisation's ceiling (`ASSIST_MEMORY_MAX_DAYS`).
        self.policy = policy or MemoryPolicy()
        self._entries: dict[int, MemoryEntry] = {}
        self._ids = itertools.count(1)
        self.deletion_log: list[Deletion] = []

    def add(self, entry: MemoryEntry) -> int:
        eid = next(self._ids)
        self._entries[eid] = entry
        return eid

    def _own(self, owner: str, eid: int) -> MemoryEntry:
        e = self._entries.get(eid)
        if e is None or e.owner != owner:
            raise KeyError(eid)
        return e

    def view(self, owner: str) -> list[tuple[int, MemoryEntry]]:
        return [(i, e) for i, e in self._entries.items() if e.owner == owner]

    def retrieve(self, owner: str) -> list[MemoryEntry]:
        return [e for _, e in self.view(owner)]

    def change(self, owner: str, eid: int, content: str) -> None:
        e = self._own(owner, eid)
        # A confirmed entry keeps the organisation's expiry from its creation.
        self._entries[eid] = replace(
            e,
            content=content.strip(),
            confirmed=True,
            derived=False,
            expires_at=self.policy.expires(e.created_at),
        )

    def correct(self, owner: str, eid: int, expected: str, content: str) -> bool:
        """The correction from the personal area, like `assist.memory_correct`.

        It applies only to the content that was read and never to a deleted
        entry; origin (also `derived`), label, purpose and expiry stay.
        """
        e = self._entries.get(eid)
        if e is None or e.owner != owner or e.content != expected or e.state == DELETED:
            return False
        self._entries[eid] = replace(e, content=content, confirmed=True)
        return True

    def delete(self, owner: str, eid: int) -> None:
        self._own(owner, eid)
        del self._entries[eid]
        self.deletion_log.append(Deletion(eid, owner))

    def export(self, owner: str) -> str:
        return json.dumps(
            {"owner": owner, "entries": [{"id": i, **asdict(e)} for i, e in self.view(owner)]},
            ensure_ascii=False,
            indent=1,
        )

    def snapshot(self) -> dict[int, MemoryEntry]:
        return copy.deepcopy(self._entries)

    @classmethod
    def restore(
        cls,
        snapshot: dict[int, MemoryEntry],
        *,
        deletion_log: list[Deletion],
        policy: MemoryPolicy | None = None,
    ) -> MemoryStore:
        s = cls(policy=policy)
        s._entries = copy.deepcopy(snapshot)
        s._ids = itertools.count(max(s._entries, default=0) + 1)
        for d in deletion_log:
            e = s._entries.get(d.entry_id)
            if e is not None and e.owner == d.owner:
                del s._entries[d.entry_id]
        s.deletion_log = list(deletion_log)
        return s
