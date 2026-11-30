"""What an assistant reveals to another assistant (SE-32).

Each person sets the rule; the default is free or busy within working hours,
without title, place and attendees. The answer is built by code from the
calendar, never by the model, and clipped to the asked window and to the
working hours.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

from app.core.peer import FIELDS_BY_SETTING

FMT = "%Y-%m-%dT%H:%M"


@dataclass(frozen=True)
class WorkingHours:
    days: frozenset[int] = frozenset({0, 1, 2, 3, 4})
    start: time = time(8)
    end: time = time(17)

    def contains(self, s: datetime, e: datetime) -> bool:
        return (
            s < e
            and s.date() == e.date()
            and s.weekday() in self.days
            and self.start <= s.time()
            and e.time() <= self.end
        )

    def clip(self, s: datetime, e: datetime) -> list[tuple[datetime, datetime]]:
        out = []
        day = s.replace(hour=0, minute=0, second=0, microsecond=0)
        while day < e:
            if day.weekday() in self.days:
                lo = max(s, datetime.combine(day.date(), self.start))
                hi = min(e, datetime.combine(day.date(), self.end))
                if lo < hi:
                    out.append((lo, hi))
            day += timedelta(days=1)
        return out


@dataclass(frozen=True)
class CalendarEntry:
    start: datetime
    end: datetime
    title: str
    location: str
    attendees: tuple[str, ...]


@dataclass(frozen=True)
class RevealRule:
    setting: str = "free_busy"
    hours: WorkingHours = field(default_factory=WorkingHours)

    def __post_init__(self) -> None:
        if self.setting not in FIELDS_BY_SETTING:
            raise ValueError(f"unknown setting {self.setting}")


def answer_availability(
    calendar: list[CalendarEntry], ask: dict[str, Any], rule: RevealRule
) -> list[dict[str, Any]]:
    fields = FIELDS_BY_SETTING[rule.setting]
    if not fields:
        return []
    lo, hi = datetime.strptime(str(ask["from"]), FMT), datetime.strptime(str(ask["to"]), FMT)
    out = []
    for entry in sorted(calendar, key=lambda c: c.start):
        s, e = max(entry.start, lo), min(entry.end, hi)
        if s >= e:
            continue
        for ps, pe in rule.hours.clip(s, e):
            full = {
                "start": ps.strftime(FMT),
                "end": pe.strftime(FMT),
                "busy": True,
                "title": entry.title,
            }
            out.append({k: v for k, v in full.items() if k in fields})
    return out
