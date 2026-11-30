"""Retention periods and the deletion run (DS-05, DS-03, DS-11).

Periods are settings with proposed values; a setting can shorten a period,
never extend it beyond the ceiling. Memory entries live until deleted or until
their own expiry. Personal access logs follow Flow P-20 (90 days). When a
person switches the personal assistant off, the next run deletes all of their
content (narrower reading of "nach Frist": no grace period). The run logs
counts only, never content.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

_DAY = 86400.0

DEFAULTS: dict[str, int | None] = {
    "case": 90,
    "journal": 30,
    "extract": 30,
    "event": 30,
    "access_log": 90,
    "memory": None,  # until deletion or the entry's own expiry (MemoryPolicy)
}
CEILINGS: dict[str, int] = {
    "case": 365,
    "journal": 90,
    "extract": 90,
    "event": 90,
    "access_log": 90,
}


class RetentionError(ValueError):
    code = "ASSIST-RETENTION-SETTING"


# Memory entries live at most 36 months after their creation (KE-19, E-19).
MEMORY_MAX_DAYS = 1095
# A deactivated account is erased at the latest 90 days after its deactivation.
LEAVER_MAX_DAYS = 90
LEAVER_DAYS = 30
# Lines of the web chat kept per person; older ones go when a new one arrives.
CHAT_LINES_KEPT = 200


class _Expiring(Protocol):
    @property
    def created_at(self) -> int: ...

    @property
    def expires_at(self) -> int | None: ...


@dataclass(frozen=True)
class MemoryPolicy:
    """The organisation's ceiling for memory entries (`ASSIST_MEMORY_MAX_DAYS`).

    Every entry gets its expiry at creation; a ceiling shortened later holds
    for older entries too, because the run takes the earlier of both.
    """

    max_days: int = MEMORY_MAX_DAYS

    def __post_init__(self) -> None:
        if not 1 <= self.max_days <= MEMORY_MAX_DAYS:
            raise RetentionError(f"memory lives 1 to {MEMORY_MAX_DAYS} days")

    def expires(self, created_at: int) -> int:
        return created_at + self.max_days * int(_DAY)

    def due(self, entry: _Expiring, *, now: float) -> bool:
        limit = self.expires(entry.created_at)
        if entry.expires_at is not None:
            limit = min(limit, entry.expires_at)
        return limit <= now


@dataclass(frozen=True)
class LeaverPolicy:
    """Days from the deactivation of an account to the erasure of its data.

    Set by `ASSIST_LEAVER_DELETE_DAYS`. Until then nothing of the person is
    used and nothing is delivered.
    """

    delete_after_days: int = LEAVER_DAYS

    def __post_init__(self) -> None:
        if not 0 <= self.delete_after_days <= LEAVER_MAX_DAYS:
            raise RetentionError(f"a leaver is erased within 0 to {LEAVER_MAX_DAYS} days")

    def erase_due(self, deactivated_at: float, *, now: float) -> bool:
        return deactivated_at + self.delete_after_days * _DAY <= now


@dataclass(frozen=True)
class Item:
    kind: str
    person: str
    created_at: float
    expires_at: float | None = None


@dataclass
class Retention:
    periods: Mapping[str, int] = field(default_factory=dict)
    log: list[dict[str, object]] = field(default_factory=list)
    _off: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for kind, days in self.periods.items():
            if kind not in CEILINGS:
                raise RetentionError(f"no period for {kind}")
            if not 0 < days <= CEILINGS[kind]:
                raise RetentionError(f"period for {kind} beyond the ceiling")

    def period_days(self, kind: str) -> int | None:
        return self.periods.get(kind, DEFAULTS[kind])

    def switched_off(self, person: str, *, at: float) -> None:
        self._off[person] = at

    def switched_on(self, person: str) -> None:
        self._off.pop(person, None)

    def _expired(self, item: Item, now: float) -> bool:
        if item.expires_at is not None and item.expires_at <= now:
            return True
        days = self.period_days(item.kind)
        return days is not None and item.created_at + days * _DAY <= now

    def sweep(self, items: Iterable[Item], *, now: float) -> list[Item]:
        kept: list[Item] = []
        off_counts: dict[str, int] = {}
        for item in items:
            off = self._off.get(item.person)
            if off is not None and off <= now:
                off_counts[item.person] = off_counts.get(item.person, 0) + 1
                continue
            if not self._expired(item, now):
                kept.append(item)
        for person, n in off_counts.items():
            self.log.append({"person": person, "deleted": n, "reason": "switched_off"})
        return kept
