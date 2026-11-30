"""Usage figures for the administration, only as sums (ASS-37, F-ASS-31, GV-28; ADR 0056).

Code counts at the end of a step: a conversation step answered for the
person, a tool call per catalog entry, a saved reminder. A row holds day,
function, catalog entry, the number of calls and the number of different
persons; never who. To count a person once per row, the counter keeps a
digest of row and person for the current and the previous day only.

The report shows sums per day or month of closed periods only: days up to
yesterday and months that have ended, by the server's UTC date. An open day
or month changes while it is read, so two readings would give single uses
away whatever a single reading hides; a range that reaches into one is
refused. A day of fewer than `MIN_GROUP`
different persons is shown as "< 5", decided by that day alone, so a day once
shown is never hidden later. A month with a hidden day is hidden as a whole:
the month minus the visible days would give the hidden days away, alone or
together, and a month is only read once all its days are closed. A filter on a
function or catalog entry whose population is below `MIN_GROUP` is refused
as a whole ("Zu wenige Personen für eine Auswertung").
"""

from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import logging
import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from app.core.aggregate import MIN_GROUP

CONVERSATIONS = "conversations"
TOOL_CALLS = "tool_calls"
REMINDERS = "reminders"
FUNCTIONS = (CONVERSATIONS, TOOL_CALLS, REMINDERS)
# A catalog entry of a tool call: `<server>/<tool>` as the catalog names them.
ITEM = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}/[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SUPPRESSED = "< 5"
PER = ("day", "month")
PARAMS = frozenset({"from", "to", "per", "function", "item"})
MAX_DAYS = 366
DEFAULT_DAYS = 30
# The digests that count a person once per row are kept for this many days.
SEEN_DAYS = 2

INVALID = "ASSIST-API-INVALID"
TOO_FEW = "ASSIST-USAGE-TOO-FEW"

log = logging.getLogger("assist.usage")


class UsageError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Cell:
    day: dt.date
    function: str
    item: str
    count: int
    persons: int


def check(function: str, item: str) -> None:
    """Only the closed set of functions; an entry only for tool calls."""
    if function not in FUNCTIONS:
        raise UsageError(INVALID)
    if (function == TOOL_CALLS) != bool(item) or (item and not ITEM.fullmatch(item)):
        raise UsageError(INVALID)


def mark(day: dt.date, function: str, item: str, person: str) -> str:
    """The digest that counts a person once per row; it names neither row nor person."""
    return hashlib.sha256(f"{day.isoformat()}\0{function}\0{item}\0{person}".encode()).hexdigest()


class UsageCounter(Protocol):
    async def record(self, day: dt.date, function: str, item: str, person: str) -> None: ...

    async def cells(self, first: dt.date, last: dt.date) -> list[Cell]: ...


@dataclass
class MemoryUsage:
    """The counter in this process, for tests and the stand-in."""

    daily: dict[tuple[dt.date, str, str], Cell] = field(default_factory=dict)
    seen: set[tuple[dt.date, str]] = field(default_factory=set)

    async def record(self, day: dt.date, function: str, item: str, person: str) -> None:
        check(function, item)
        keep = day - dt.timedelta(days=SEEN_DAYS - 1)
        self.seen = {s for s in self.seen if s[0] >= keep}
        digest = mark(day, function, item, person)
        new = (day, digest) not in self.seen
        self.seen.add((day, digest))
        key = (day, function, item)
        cell = self.daily.get(key, Cell(day, function, item, 0, 0))
        self.daily[key] = replace(cell, count=cell.count + 1, persons=cell.persons + int(new))

    async def cells(self, first: dt.date, last: dt.date) -> list[Cell]:
        return [c for c in self.daily.values() if first <= c.day <= last]


async def count(
    counter: UsageCounter | None, at: dt.datetime | float, function: str, item: str, person: str
) -> None:
    """Count one use at the end of a step; a failure never undoes the step."""
    if counter is None or not person:
        return
    when = at if isinstance(at, dt.datetime) else dt.datetime.fromtimestamp(at, dt.UTC)
    try:
        await counter.record(when.astimezone(dt.UTC).date(), function, item, person)
    except Exception:  # noqa: BLE001 - the figure is lost, the person's step is not
        log.warning("usage.not_counted", extra={"function": function})


@dataclass(frozen=True)
class Query:
    first: dt.date
    last: dt.date
    per: str
    function: str | None
    item: str | None
    # The last closed day: nothing after it is read, also not for the hiding.
    closed: dt.date


def _date(value: str) -> dt.date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise UsageError(INVALID)
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise UsageError(INVALID) from None


def _month_end(day: dt.date) -> dt.date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def parse_query(params: Mapping[str, str], *, today: dt.date) -> Query:
    """The report's parameters; anything else, also a name of a person, is refused."""
    if set(params) - PARAMS:
        raise UsageError(INVALID)
    per = params.get("per", "day")
    if per not in PER:
        raise UsageError(INVALID)
    closed = today - dt.timedelta(days=1)
    # The last day a period of this kind has closed: yesterday, or the last month's end.
    horizon = closed if per == "day" else today.replace(day=1) - dt.timedelta(days=1)
    last = _date(params["to"]) if "to" in params else horizon
    first = _date(params["from"]) if "from" in params else last - dt.timedelta(DEFAULT_DAYS - 1)
    if per == "month":
        first, last = first.replace(day=1), _month_end(last)
    if first > last or last > horizon:
        raise UsageError(INVALID)
    if (last - first).days >= MAX_DAYS:
        raise UsageError(INVALID)
    function, item = params.get("function"), params.get("item")
    if item is not None and function != TOOL_CALLS:
        raise UsageError(INVALID)
    if function is not None:
        check(function, item or ("x/x" if function == TOOL_CALLS else ""))
    return Query(first, last, per, function, item, closed)


def fetch_range(q: Query) -> tuple[dt.date, dt.date]:
    """The asked days up to the last closed day; months are whole already."""
    return q.first, min(q.last, q.closed)


def _shown(count: int, persons: int) -> int | str:
    return count if persons >= MIN_GROUP else SUPPRESSED


def report(cells: list[Cell], q: Query) -> dict[str, Any]:
    chosen = [
        c
        for c in cells
        if c.day <= q.closed
        and (q.function is None or c.function == q.function)
        and (q.item is None or c.item == q.item)
    ]
    if q.function is not None:
        # The population of the filter: at least the most persons of one of its cells.
        within = [c.persons for c in chosen if q.first <= c.day <= q.last]
        if max(within, default=0) < MIN_GROUP:
            raise UsageError(TOO_FEW)
    rows: list[dict[str, Any]] = []
    if q.per == "month":
        months: dict[tuple[str, str, str], list[Cell]] = defaultdict(list)
        for c in chosen:
            if q.first <= c.day <= q.last:
                months[(c.day.strftime("%Y-%m"), c.function, c.item)].append(c)
        for (period, function, item), group in months.items():
            # A hidden day hides the month: its sum minus the visible days
            # would be the hidden days' count, whatever was read before. With
            # every day visible, the month adds nothing to its days.
            whole = all(c.persons >= MIN_GROUP for c in group)
            rows.append(
                {
                    "period": period,
                    "function": function,
                    "item": item,
                    "count": sum(c.count for c in group) if whole else SUPPRESSED,
                }
            )
    else:
        for c in chosen:
            if q.first <= c.day <= q.last:
                rows.append(
                    {
                        "period": c.day.isoformat(),
                        "function": c.function,
                        "item": c.item,
                        "count": _shown(c.count, c.persons),
                    }
                )
    rows.sort(key=lambda r: (r["period"], r["function"], r["item"]))
    return {
        "from": q.first.isoformat(),
        "to": q.last.isoformat(),
        "per": q.per,
        "closed_until": q.closed.isoformat(),
        "min_group": MIN_GROUP,
        "rows": rows,
    }
