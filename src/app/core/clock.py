"""Date and time arithmetic (FA-24): computed here, never by the model.

Holidays come from the company profile: an entry counts only if it starts
with an ISO date. A local time that does not exist (spring change) is
refused; one that exists twice (autumn change) needs an explicit `fold`.
Every proposal is described with weekday, date, time and zone.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\b")
_WEEKDAYS = {
    "de": ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}
_ABBR_DE = {"CET": "MEZ", "CEST": "MESZ"}


class ClockError(ValueError):
    code = "ASSIST-CLOCK-TIME"


def holidays_from_profile(entries: Iterable[str]) -> frozenset[date]:
    out = set()
    for entry in entries:
        m = _ISO.match(entry.strip())
        if m:
            out.add(date(int(m[1]), int(m[2]), int(m[3])))
    return frozenset(out)


def to_utc(local: datetime, zone: ZoneInfo, *, fold: int | None = None) -> datetime:
    if local.tzinfo is not None:
        raise ClockError("expected a local wall-clock time")
    candidates = {}
    for f in (0, 1):
        aware = local.replace(tzinfo=zone, fold=f)
        utc = aware.astimezone(UTC)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            candidates[f] = utc
    if not candidates:
        raise ClockError("this local time does not exist in the zone")
    if len(set(candidates.values())) > 1:
        if fold is None:
            raise ClockError("this local time exists twice; choose which one")
        return candidates[fold]
    return next(iter(candidates.values()))


def describe(moment: datetime, zone: ZoneInfo, lang: str) -> str:
    if moment.tzinfo is None:
        raise ClockError("expected an aware time")
    local = moment.astimezone(zone)
    abbr = local.tzname() or ""
    day = _WEEKDAYS["de" if lang == "de" else "en"][local.weekday()]
    if lang == "de":
        return (
            f"{day}, {local:%d.%m.%Y}, {local:%H:%M} Uhr ({zone.key}, {_ABBR_DE.get(abbr, abbr)})"
        )
    return f"{day}, {local:%Y-%m-%d}, {local:%H:%M} ({zone.key}, {abbr})"


def is_working_day(d: date, holidays: frozenset[date]) -> bool:
    return d.weekday() < 5 and d not in holidays  # noqa: PLR2004


def add_working_days(start: date, n: int, holidays: frozenset[date]) -> date:
    if n < 0:
        raise ClockError("only forward")
    d = start
    while n:
        d += timedelta(days=1)
        if is_working_day(d, holidays):
            n -= 1
    return d
