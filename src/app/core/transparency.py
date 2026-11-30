"""What the transparency page of a person shows (FA-76, SE-34).

Standing grants, sources read per day, memory entries, actions with their
journal and the exchanges with other assistants. Every read of a source and
every action is also an entry of the governance chain, without content; the
page and the chain are checked against each other.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.core.governance import Chain


@dataclass
class SourceReads:
    chain: Chain
    _rows: dict[str, dict[str, set[str]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(set))
    )

    def record(self, person: str, day: str, source: str) -> None:
        if source not in self._rows[person][day]:
            self._rows[person][day].add(source)
            self.chain.append(
                "source.read",
                actor="assist-core",
                subject=person,
                facts={"day": day, "source": source},
            )

    def of(self, person: str) -> list[dict[str, Any]]:
        return [{"day": d, "sources": sorted(s)} for d, s in sorted(self._rows[person].items())]


@dataclass
class ActionJournal:
    chain: Chain
    _rows: dict[str, list[dict[str, str]]] = field(default_factory=lambda: defaultdict(list))

    def record(self, person: str, action: str, *, origin: str, undo: str) -> None:
        e = self.chain.append(
            "action.done",
            actor="assist-gate",
            subject=person,
            facts={"action": action, "origin": origin},
        )
        self._rows[person].append(
            {"seq": str(e.seq), "action": action, "origin": origin, "undo": undo}
        )

    def of(self, person: str) -> list[dict[str, str]]:
        return list(self._rows[person])
