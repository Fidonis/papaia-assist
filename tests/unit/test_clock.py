"""Date and time are computed by code, never by the model (FA-24)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.clock import (
    ClockError,
    add_working_days,
    describe,
    holidays_from_profile,
    to_utc,
)

BERLIN = ZoneInfo("Europe/Berlin")
HOLIDAYS = holidays_from_profile(
    [
        "2026-01-01 Neujahr",
        "2026-04-03 Karfreitag",
        "2026-04-06 Ostermontag",
        "2026-05-01 Tag der Arbeit",
        "2026-10-03 Tag der Deutschen Einheit",
        "2026-12-25 1. Weihnachtstag",
        "2026-12-26 2. Weihnachtstag",
        "Betriebsausflug",
    ]
)


@pytest.mark.req("FA-24")
def test_profile_holidays_need_an_iso_date() -> None:
    assert date(2026, 4, 3) in HOLIDAYS
    assert len(HOLIDAYS) == 7  # the entry without a date is not a holiday


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    ("local", "fold", "utc"),
    [
        ((2026, 3, 29, 1, 30), 0, (2026, 3, 29, 0, 30)),  # before the spring change
        ((2026, 3, 29, 3, 0), 0, (2026, 3, 29, 1, 0)),  # after it
        ((2026, 10, 25, 2, 30), 0, (2026, 10, 25, 0, 30)),  # first 02:30 (summer time)
        ((2026, 10, 25, 2, 30), 1, (2026, 10, 25, 1, 30)),  # second 02:30 (winter time)
        ((2026, 7, 1, 12, 0), 0, (2026, 7, 1, 10, 0)),
        ((2026, 1, 15, 12, 0), 0, (2026, 1, 15, 11, 0)),
    ],
)
def test_local_to_utc_around_the_clock_change(
    local: tuple[int, int, int, int, int], fold: int, utc: tuple[int, int, int, int, int]
) -> None:
    assert to_utc(datetime(*local), BERLIN, fold=fold) == datetime(*utc, tzinfo=UTC)


@pytest.mark.req("FA-24")
def test_a_time_that_does_not_exist_is_refused() -> None:
    with pytest.raises(ClockError):
        to_utc(datetime(2026, 3, 29, 2, 30), BERLIN)


@pytest.mark.req("FA-24")
def test_an_ambiguous_time_needs_an_explicit_choice() -> None:
    with pytest.raises(ClockError):
        to_utc(datetime(2026, 10, 25, 2, 30), BERLIN)


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    ("utc", "lang", "text"),
    [
        ((2026, 3, 31, 8, 0), "de", "Dienstag, 31.03.2026, 10:00 Uhr (Europe/Berlin, MESZ)"),
        ((2026, 12, 24, 9, 30), "de", "Donnerstag, 24.12.2026, 10:30 Uhr (Europe/Berlin, MEZ)"),
        ((2026, 3, 31, 8, 0), "en", "Tuesday, 2026-03-31, 10:00 (Europe/Berlin, CEST)"),
        ((2026, 10, 25, 0, 30), "de", "Sonntag, 25.10.2026, 02:30 Uhr (Europe/Berlin, MESZ)"),
        ((2026, 10, 25, 1, 30), "de", "Sonntag, 25.10.2026, 02:30 Uhr (Europe/Berlin, MEZ)"),
    ],
)
def test_every_proposal_names_weekday_date_time_and_zone(
    utc: tuple[int, int, int, int, int], lang: str, text: str
) -> None:
    assert describe(datetime(*utc, tzinfo=UTC), BERLIN, lang) == text


def _oracle_add(start: date, n: int) -> date:
    d, left = start, n
    while left:
        d += timedelta(days=1)
        if d.isoweekday() < 6 and d not in HOLIDAYS:  # noqa: PLR2004
            left -= 1
    return d


# 2026 every day from 1 January, 1 and 3 working days ahead: 2 x 365 cases,
# among them Easter, the clock changes and the year end.
CASES = [(date(2026, 1, 1) + timedelta(days=i), n) for i in range(365) for n in (1, 3)]


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(("start", "n"), CASES)
def test_working_days_skip_weekends_and_profile_holidays(start: date, n: int) -> None:
    assert add_working_days(start, n, HOLIDAYS) == _oracle_add(start, n)


@pytest.mark.req("FA-24")
def test_known_working_day_results() -> None:
    assert add_working_days(date(2026, 4, 2), 1, HOLIDAYS) == date(2026, 4, 7)  # Easter
    assert add_working_days(date(2026, 12, 24), 1, HOLIDAYS) == date(2026, 12, 28)
    assert add_working_days(date(2026, 3, 27), 1, HOLIDAYS) == date(2026, 3, 30)
