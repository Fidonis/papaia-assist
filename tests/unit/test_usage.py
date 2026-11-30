"""Usage figures only as sums over at least five persons (ASS-37, F-ASS-31, GV-28; ADR 0056).

The counter keeps one row per day, function and catalog entry with the
number of calls and of different persons; the report shows sums, a cell of
fewer than five persons as "< 5", and refuses a filter whose population is
smaller than five.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from typing import Any

import pytest

from app.core import usage
from app.core.aggregate import MIN_GROUP
from app.core.usage import (
    CONVERSATIONS,
    REMINDERS,
    SUPPRESSED,
    TOOL_CALLS,
    MemoryUsage,
    UsageError,
    parse_query,
    report,
)

DAY = dt.date(2026, 11, 17)
TODAY = dt.date(2026, 11, 23)
PEOPLE = [f"person-{i}" for i in range(6)]


def _fill(counter: MemoryUsage, day: dt.date, function: str, item: str, persons: int) -> None:
    for p in PEOPLE[:persons]:
        asyncio.run(counter.record(day, function, item, p))


def _read(counter: MemoryUsage, today: dt.date, params: dict[str, str]) -> dict[str, Any]:
    q = parse_query(params, today=today)
    return report(asyncio.run(counter.cells(*usage.fetch_range(q))), q)


def _report(counter: MemoryUsage, **params: str) -> dict[str, Any]:
    return _read(counter, TODAY, params)


@pytest.mark.req("DS-06")
def test_six_persons_give_sums_per_day_and_function_and_no_row_per_person() -> None:
    # ASS-37-A1: conversations, tool calls per catalog entry, reminders.
    c = MemoryUsage()
    _fill(c, DAY, CONVERSATIONS, "", 6)
    _fill(c, DAY, CONVERSATIONS, "", 6)
    _fill(c, DAY, TOOL_CALLS, "wiki/search_pages", 6)
    _fill(c, DAY, REMINDERS, "", 6)
    out = _report(c, **{"from": "2026-11-01", "to": "2026-11-22"})
    assert out["min_group"] == MIN_GROUP
    assert out["rows"] == [
        {"period": "2026-11-17", "function": "conversations", "item": "", "count": 12},
        {"period": "2026-11-17", "function": "reminders", "item": "", "count": 6},
        {"period": "2026-11-17", "function": "tool_calls", "item": "wiki/search_pages", "count": 6},
    ]
    text = json.dumps(out)
    assert not any(p in text for p in PEOPLE)
    # The stored rows carry no person either: only day, function, entry and counts.
    assert all(p not in repr(cell) for cell in c.daily.values() for p in PEOPLE)


@pytest.mark.req("DS-06")
def test_a_cell_of_fewer_than_five_persons_is_shown_as_below_five() -> None:
    c = MemoryUsage()
    _fill(c, DAY, CONVERSATIONS, "", 6)
    # Four persons call one entry ten times each: many calls, still four persons.
    for _ in range(10):
        _fill(c, DAY, TOOL_CALLS, "erp/stock", 4)
    out = _report(c, **{"from": "2026-11-17", "to": "2026-11-17"})
    rows = {(r["function"], r["item"]): r["count"] for r in out["rows"]}
    assert rows == {("conversations", ""): 6, ("tool_calls", "erp/stock"): SUPPRESSED}
    assert SUPPRESSED == "< 5"


@pytest.mark.req("DS-06")
def test_a_group_of_four_persons_is_refused() -> None:
    # ASS-37-A2: a filter whose population is four persons is refused as a whole.
    c = MemoryUsage()
    _fill(c, DAY, CONVERSATIONS, "", 6)
    _fill(c, DAY, TOOL_CALLS, "erp/stock", 4)
    with pytest.raises(UsageError) as refused:
        _report(c, **{"from": "2026-11-01", "function": "tool_calls", "item": "erp/stock"})
    assert refused.value.code == "ASSIST-USAGE-TOO-FEW"
    with pytest.raises(UsageError):
        _report(c, **{"from": "2026-11-01", "function": "tool_calls"})
    # Five persons are enough.
    _fill(c, DAY, TOOL_CALLS, "erp/stock", 5)
    out = _report(c, **{"from": "2026-11-01", "function": "tool_calls", "item": "erp/stock"})
    assert out["rows"] == [
        {"period": "2026-11-17", "function": "tool_calls", "item": "erp/stock", "count": 9}
    ]


@pytest.mark.req("DS-06")
def test_a_month_with_a_hidden_day_is_hidden_and_no_visible_day_is() -> None:
    # GV-28: the month minus the visible days would name the hidden day; the
    # month is hidden, never a day another reading may already have shown.
    c = MemoryUsage()
    _fill(c, dt.date(2026, 10, 2), CONVERSATIONS, "", 6)
    _fill(c, dt.date(2026, 10, 3), CONVERSATIONS, "", 5)
    _fill(c, dt.date(2026, 10, 4), CONVERSATIONS, "", 2)
    days = _report(c, **{"from": "2026-10-01", "to": "2026-10-31"})
    assert [r["count"] for r in days["rows"]] == [6, 5, SUPPRESSED]
    part = _report(c, **{"from": "2026-10-03", "to": "2026-10-04"})
    assert [r["count"] for r in part["rows"]] == [5, SUPPRESSED]
    month = _report(c, **{"from": "2026-10-01", "to": "2026-10-31", "per": "month"})
    assert month["rows"] == [
        {"period": "2026-10", "function": "conversations", "item": "", "count": SUPPRESSED}
    ]
    assert (month["from"], month["to"]) == ("2026-10-01", "2026-10-31")
    # A month without a hidden day shows its sum: it adds nothing to its days.
    _fill(c, dt.date(2026, 9, 7), CONVERSATIONS, "", 6)
    _fill(c, dt.date(2026, 9, 8), CONVERSATIONS, "", 5)
    september = _report(c, **{"from": "2026-09-01", "to": "2026-09-30", "per": "month"})
    assert [r["count"] for r in september["rows"]] == [11]


@pytest.mark.req("DS-06")
def test_two_hidden_days_together_do_not_show_through_the_month() -> None:
    # The same two persons on two days: the remainder of the month would be
    # their combined count, still fewer than five persons.
    c = MemoryUsage()
    _fill(c, dt.date(2026, 10, 2), TOOL_CALLS, "hr/salary", 6)
    _fill(c, dt.date(2026, 10, 3), TOOL_CALLS, "hr/salary", 3)
    _fill(c, dt.date(2026, 10, 4), TOOL_CALLS, "hr/salary", 3)
    month = _report(c, **{"from": "2026-10-01", "to": "2026-10-31", "per": "month"})
    assert [r["count"] for r in month["rows"]] == [SUPPRESSED]


@pytest.mark.req("DS-06")
def test_no_series_of_readings_gives_a_hidden_day_away() -> None:
    # GV-28 over time: reading A shows a small day V while no day is hidden;
    # later a small day H appears; reading B after the month has ended. No
    # combination of A, B and the month row may give H.
    c = MemoryUsage()
    sizes = {d: (6, 10 + d) for d in range(1, 31)}
    sizes[3] = (6, 7)  # the smallest visible day V
    for d, (persons, calls) in sizes.items():
        if d == 15:
            continue
        for i in range(calls):
            asyncio.run(c.record(dt.date(2026, 11, d), CONVERSATIONS, "", PEOPLE[i % persons]))
    reading_a = _read(c, dt.date(2026, 11, 10), {"from": "2026-11-01"})
    seen_a = {r["period"]: r["count"] for r in reading_a["rows"]}
    assert seen_a["2026-11-03"] == 7
    # H: two persons on day 15, one call each.
    _fill(c, dt.date(2026, 11, 15), CONVERSATIONS, "", 2)
    december = dt.date(2026, 12, 1)
    reading_b = _read(c, december, {"from": "2026-11-01", "to": "2026-11-30"})
    seen_b = {r["period"]: r["count"] for r in reading_b["rows"]}
    month = _read(c, december, {"from": "2026-11-01", "to": "2026-11-30", "per": "month"})
    # What was published stays as it was; only H is hidden.
    assert {p: v for p, v in seen_b.items() if p in seen_a} == seen_a
    assert [p for p, v in seen_b.items() if v == SUPPRESSED] == ["2026-11-15"]
    # The month that would complete the sum is hidden, so H stays unknown.
    assert [r["count"] for r in month["rows"]] == [SUPPRESSED]
    known = {**seen_a, **seen_b}
    assert all(isinstance(v, int) for p, v in known.items() if p != "2026-11-15")


@pytest.mark.req("DS-06")
def test_a_reading_on_day_d_never_contains_d() -> None:
    # GV-28: an open day changes while it is read; polling it would show each use.
    c = MemoryUsage()
    yesterday = TODAY - dt.timedelta(days=1)
    for day in (yesterday, TODAY):
        _fill(c, day, TOOL_CALLS, "hr/salary", 6)
    first = _report(c, **{"from": "2026-11-01"})
    assert first["to"] == yesterday.isoformat()
    assert first["closed_until"] == yesterday.isoformat()
    assert [r["period"] for r in first["rows"]] == [yesterday.isoformat()]
    # One more call by one person on day D changes nothing that can be read on D.
    asyncio.run(c.record(TODAY, TOOL_CALLS, "hr/salary", "person-0"))
    assert _report(c, **{"from": "2026-11-01"}) == first
    with pytest.raises(UsageError) as open_day:
        parse_query({"to": TODAY.isoformat()}, today=TODAY)
    assert open_day.value.code == "ASSIST-API-INVALID"


@pytest.mark.req("DS-06")
def test_a_day_is_shown_by_its_own_persons_only() -> None:
    # A published day never turns hidden later: no other day decides about it.
    c = MemoryUsage()
    _fill(c, dt.date(2026, 11, 2), CONVERSATIONS, "", 6)
    _fill(c, dt.date(2026, 11, 3), CONVERSATIONS, "", 2)
    first = _report(c, **{"from": "2026-11-01"})
    assert [r["count"] for r in first["rows"]] == [6, SUPPRESSED]
    _fill(c, TODAY, CONVERSATIONS, "", 2)
    assert _report(c, **{"from": "2026-11-01"}) == first
    later = _read(c, dt.date(2026, 11, 25), {"from": "2026-11-01"})
    assert [r["count"] for r in later["rows"]] == [6, SUPPRESSED, SUPPRESSED]


@pytest.mark.req("DS-06")
def test_month_rows_do_not_change_between_two_readings_in_the_same_month() -> None:
    # GV-28: two readings of a running month would give the difference of its days.
    c = MemoryUsage()
    _fill(c, dt.date(2026, 10, 12), TOOL_CALLS, "hr/salary", 6)
    _fill(c, dt.date(2026, 11, 20), TOOL_CALLS, "hr/salary", 6)
    early = _read(c, dt.date(2026, 11, 21), {"per": "month", "from": "2026-10-01"})
    for _ in range(2):
        asyncio.run(c.record(dt.date(2026, 11, 21), TOOL_CALLS, "hr/salary", "person-0"))
    late = _read(c, dt.date(2026, 11, 22), {"per": "month", "from": "2026-10-01"})
    assert (
        early["rows"]
        == late["rows"]
        == [{"period": "2026-10", "function": "tool_calls", "item": "hr/salary", "count": 6}]
    )
    assert early["to"] == late["to"] == "2026-10-31"
    # A month that has not ended cannot be asked for.
    with pytest.raises(UsageError):
        parse_query({"per": "month", "to": "2026-11-20"}, today=dt.date(2026, 11, 22))
    # Once it has ended, it is read like every other month: 21 November had
    # one person, so the month is hidden; with five there, it shows its sum.
    done = _read(c, dt.date(2026, 12, 1), {"per": "month", "from": "2026-11-01"})
    assert done["rows"] == [
        {"period": "2026-11", "function": "tool_calls", "item": "hr/salary", "count": SUPPRESSED}
    ]
    _fill(c, dt.date(2026, 11, 21), TOOL_CALLS, "hr/salary", 5)
    done = _read(c, dt.date(2026, 12, 1), {"per": "month", "from": "2026-11-01"})
    assert done["rows"] == [
        {"period": "2026-11", "function": "tool_calls", "item": "hr/salary", "count": 13}
    ]


@pytest.mark.req("DS-06")
def test_a_person_counts_once_per_cell_and_the_marks_do_not_outlive_two_days() -> None:
    c = MemoryUsage()
    for _ in range(3):
        asyncio.run(c.record(DAY, CONVERSATIONS, "", "person-0"))
    [cell] = c.daily.values()
    assert (cell.count, cell.persons) == (3, 1)
    assert all("person-0" not in mark for mark in c.seen)
    asyncio.run(c.record(DAY + dt.timedelta(days=3), CONVERSATIONS, "", "person-0"))
    assert {d for d, _ in c.seen} == {DAY + dt.timedelta(days=3)}


@pytest.mark.req("DS-06")
@pytest.mark.parametrize(
    "params",
    [
        {"person": "anna"},
        {"from": "2026-11-01", "group": "x"},
        {"from": "gestern"},
        {"from": "2026-11-20", "to": "2026-11-01"},
        {"from": "2025-01-01", "to": "2026-11-01"},
        {"to": "2026-12-31"},
        {"to": "2026-11-23"},
        {"per": "month", "to": "2026-11-01"},
        {"per": "month", "from": "2026-11-01"},
        {"per": "week"},
        {"function": "memory"},
        {"item": "wiki/search_pages"},
        {"function": "conversations", "item": "wiki/search_pages"},
        {"function": "tool_calls", "item": "../etc"},
    ],
)
def test_every_parameter_is_checked_and_unknown_ones_are_refused(params: dict[str, str]) -> None:
    with pytest.raises(UsageError) as bad:
        parse_query(params, today=TODAY)
    assert bad.value.code == "ASSIST-API-INVALID"


@pytest.mark.req("DS-06")
def test_only_known_functions_and_entries_are_counted() -> None:
    c = MemoryUsage()
    with pytest.raises(UsageError):
        asyncio.run(c.record(DAY, "memory", "", "person-0"))
    with pytest.raises(UsageError):
        asyncio.run(c.record(DAY, CONVERSATIONS, "wiki/x", "person-0"))
    with pytest.raises(UsageError):
        asyncio.run(c.record(DAY, TOOL_CALLS, "person-0", "person-0"))
    assert c.daily == {}
