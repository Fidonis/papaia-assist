"""Calendar entries from CalDAV (FA-20, DS-04): a small iCalendar reader.

Calendar data is foreign content (AR-04): anyone who can send an invitation
writes into it. The reader therefore takes only start, end, summary, class,
categories, status and recurrence of a VEVENT, never attendees, organiser,
description, location or the properties of sub-components (an alarm's summary
does not become the title).

- Only `CLASS:PUBLIC` (or no class, as RFC 5545 defaults) shows a title;
  private, confidential and unknown classes are busy time without a title,
  as are entries in an excluded category.
- Cancelled entries are no busy time.
- `TZID` is resolved with the zone database, `Z` is UTC. An unknown zone
  refuses the calendar (`CalendarDataError`) instead of guessing a time.
- The server is asked to expand recurrences. Where it did not, a recurring
  entry it returned for the day lands on that day at its local wall-clock
  time, as busy time only, since an overridden instance may differ.

Checked against fixed calendar data and a stand-in, not a live server.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.connectors.calendar_entry import CalendarEntry

Props = dict[str, tuple[dict[str, str], str]]


class CalendarDataError(ValueError):
    """Calendar data the reader cannot place in time."""


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _zone(params: dict[str, str]) -> tzinfo:
    if "TZID" not in params:
        return UTC
    try:
        return ZoneInfo(params["TZID"].strip('"'))
    except (ZoneInfoNotFoundError, ValueError):
        raise CalendarDataError("unknown time zone") from None


def _when(params: dict[str, str], value: str) -> datetime:
    try:
        if len(value) == 8:  # noqa: PLR2004 - all-day date
            d = date(int(value[:4]), int(value[4:6]), int(value[6:8]))
            return datetime.combine(d, time(0), UTC)
        dt = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")  # noqa: DTZ007
    except ValueError:
        raise CalendarDataError("unreadable date") from None
    if value.endswith("Z"):
        return dt.replace(tzinfo=UTC)
    return dt.replace(tzinfo=_zone(params)).astimezone(UTC)


def _onto(day: tuple[datetime, datetime], event: Props) -> tuple[datetime, datetime]:
    """A recurring entry moved to the same local wall-clock time on `day`."""
    params, value = event["DTSTART"]
    zone = UTC if value.endswith("Z") else _zone(params)
    start = _when(params, value)
    end = _when(*event["DTEND"]) if "DTEND" in event else start
    local = start.astimezone(zone)
    on_day = day[0].astimezone(zone).date()
    moved = datetime.combine(on_day, local.timetz().replace(tzinfo=None), zone)
    return moved.astimezone(UTC), moved.astimezone(UTC) + (end - start)


def _entry(
    event: Props, excluded: set[str], day: tuple[datetime, datetime] | None
) -> CalendarEntry | None:
    if "DTSTART" not in event or event.get("STATUS", ({}, ""))[1].upper() == "CANCELLED":
        return None
    start = _when(*event["DTSTART"])
    end = _when(*event["DTEND"]) if "DTEND" in event else start
    cls = event.get("CLASS", ({}, "PUBLIC"))[1].upper()
    cats = {c.strip().lower() for c in event.get("CATEGORIES", ({}, ""))[1].split(",") if c.strip()}
    private = cls != "PUBLIC" or bool(cats & excluded)
    if day is not None and "RRULE" in event and not (start < day[1] and end > day[0]):
        start, end = _onto(day, event)
        private = True
    title = None if private else event.get("SUMMARY", ({}, ""))[1] or None
    return CalendarEntry(start, end, title, private)


def busy_from_ics(
    text: str,
    *,
    excluded_categories: Iterable[str],
    day: tuple[datetime, datetime] | None = None,
) -> list[CalendarEntry]:
    excluded = {c.lower() for c in excluded_categories}
    out: list[CalendarEntry] = []
    event: Props | None = None
    depth = 0  # sub-components of the event (alarms) are skipped
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            event, depth = {}, 0
            continue
        if event is None:
            continue
        if line.startswith("BEGIN:"):
            depth += 1
            continue
        if line.startswith("END:") and depth:
            depth -= 1
            continue
        if line == "END:VEVENT":
            entry = _entry(event, excluded, day)
            if entry is not None:
                out.append(entry)
            event = None
            continue
        if depth or ":" not in line:
            continue
        head, value = line.split(":", 1)
        name, *rest = head.split(";")
        params = dict(p.split("=", 1) for p in rest if "=" in p)
        event.setdefault(name.upper(), (params, value))
    return out
