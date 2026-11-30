"""Personal calendar rules (FA-23): structured settings, checked by code.

Buffer, travel time, core hours and protected blocks are fields, not prose.
The model may read them and may propose a change; a change takes effect only
when the person confirms it. Slot proposals are computed here and checked
against every rule; times are computed with `app.core.clock` (FA-24).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.clock import is_working_day

_STEP = timedelta(minutes=15)
_FIELDS = ("buffer_min", "travel_min", "core", "protected")


@dataclass(frozen=True)
class Busy:
    start: datetime
    end: datetime
    onsite: bool = False


@dataclass(frozen=True)
class RuleChange:
    field: str
    value: object
    origin: str


@dataclass
class CalendarRules:
    person: str
    zone: ZoneInfo
    core: tuple[time, time]
    buffer_min: int = 0
    travel_min: int = 0
    protected: tuple[tuple[int, time, time], ...] = ()  # weekday, start, end

    def apply(self, change: RuleChange, *, confirmed_by: str | None) -> None:
        if confirmed_by != self.person:
            raise PermissionError("a rule changes only when the person confirms it")
        if change.field not in _FIELDS:
            raise ValueError("unknown rule")
        setattr(self, change.field, change.value)


Slot = tuple[datetime, datetime]


def _gap_needed(r: CalendarRules, a_onsite: bool, b_onsite: bool) -> timedelta:
    minutes = r.buffer_min + (r.travel_min if a_onsite != b_onsite or a_onsite else 0)
    return timedelta(minutes=minutes)


def violations(
    r: CalendarRules,
    busy: Sequence[Busy],
    slot: Slot,
    *,
    onsite: bool,
    holidays: frozenset[date],
) -> list[str]:
    start, end = slot
    ls, le = start.astimezone(r.zone), end.astimezone(r.zone)
    found = []
    if ls.date() != le.date() or not is_working_day(ls.date(), holidays):
        found.append("holiday" if ls.date() in holidays else "workday")
    if ls.time() < r.core[0] or le.time() > r.core[1] or le.date() != ls.date():
        found.append("core")
    for wd, ps, pe in r.protected:
        if ls.weekday() == wd and ls.time() < pe and le.time() > ps:
            found.append("protected")
    for b in busy:
        if start < b.end and end > b.start:
            found.append("busy")
            continue
        need = _gap_needed(r, b.onsite, onsite)
        gap = start - b.end if b.end <= start else b.start - end
        if gap < need:
            plain = timedelta(minutes=r.buffer_min)
            found.append("buffer" if gap < plain else "travel")
    return found


def propose_slots(
    r: CalendarRules,
    busy: Sequence[Busy],
    *,
    start: date,
    days: int,
    minutes: int,
    onsite: bool,
    holidays: frozenset[date],
    count: int = 3,
) -> list[Slot]:
    out: list[Slot] = []
    length = timedelta(minutes=minutes)
    for d in range(days):
        day = start + timedelta(days=d)
        if not is_working_day(day, holidays):
            continue
        t = datetime.combine(day, r.core[0], r.zone)
        last = datetime.combine(day, r.core[1], r.zone)
        while t + length <= last and len(out) < count:
            slot = (t.astimezone(UTC), (t + length).astimezone(UTC))
            if not violations(r, busy, slot, onsite=onsite, holidays=holidays):
                out.append(slot)
                t += length + timedelta(minutes=r.buffer_min)
            else:
                t += _STEP
        if len(out) >= count:
            break
    return out
