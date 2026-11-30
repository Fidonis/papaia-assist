"""Work queue with ranking (OP-04): backlog instead of loss.

Conversation comes before classification, classification before the
overview. One model slot is reserved for conversation, so a long
classification never blocks an answer; the shared slot takes the highest
ranked job. The backlog per kind is visible. The production queue lives in
assist-db; this class holds the ordering rules.
"""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field

RANK = ("chat", "classify", "overview")


@dataclass(frozen=True)
class Job:
    kind: str
    ref: str
    at: float = 0.0


@dataclass
class WorkQueue:
    _heap: list[tuple[int, float, int, Job]] = field(default_factory=list)
    _seq: itertools.count[int] = field(default_factory=itertools.count)

    def __len__(self) -> int:
        return len(self._heap)

    def push(self, job: Job, *, at: float) -> None:
        if job.kind not in RANK:
            raise ValueError(f"unknown job kind {job.kind}")
        j = Job(job.kind, job.ref, at)
        heapq.heappush(self._heap, (RANK.index(job.kind), at, next(self._seq), j))

    def can_pop(self, *, lane: str) -> bool:
        if not self._heap:
            return False
        return lane != "chat" or self._heap[0][3].kind == "chat"

    def pop(self, *, lane: str) -> Job | None:
        if not self.can_pop(lane=lane):
            return None
        return heapq.heappop(self._heap)[3]

    def backlog(self, *, now: float) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for _, at, _, job in self._heap:
            b = out.setdefault(job.kind, {"count": 0, "oldest_s": 0.0})
            b["count"] += 1
            b["oldest_s"] = max(b["oldest_s"], now - at)
        return out
