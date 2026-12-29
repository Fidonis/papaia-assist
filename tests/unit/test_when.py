"""The time reader of reminders (F-ASS-12, ASS-13-A2; FA-24): code resolves, never the model.

The table holds 40 expressions with their expected moment at a fixed clock:
relative, absolute, weekday, "in zwei Stunden", "Ende des Monats" and both
changes of summer time. An expression the reader cannot resolve gives None,
which the caller turns into a question; it never guesses a moment.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.core.when import resolve

BERLIN = ZoneInfo("Europe/Berlin")
# Friday, 20 November 2026, 15:00 in Berlin (ASS-13-A1).
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)
# Friday before the spring change (Sunday 28 March 2027, 02:00 -> 03:00).
SPRING = datetime(2027, 3, 26, 14, 0, tzinfo=UTC)
# Sunday 28 March 2027, 01:30 CET: half an hour before the change.
SPRING_NIGHT = datetime(2027, 3, 28, 0, 30, tzinfo=UTC)
# Saturday before the autumn change (Sunday 31 October 2027, 03:00 -> 02:00).
AUTUMN = datetime(2027, 10, 30, 13, 0, tzinfo=UTC)

TABLE = [
    (FRIDAY, "morgen um neun", "2026-11-21T09:00+01:00"),
    (FRIDAY, "Morgen um 9 Uhr", "2026-11-21T09:00+01:00"),
    (FRIDAY, "morgen früh", "2026-11-21T08:00+01:00"),
    (FRIDAY, "morgen Abend", "2026-11-21T18:00+01:00"),
    (FRIDAY, "morgen vormittag", "2026-11-21T10:00+01:00"),
    (FRIDAY, "übermorgen um 14:30", "2026-11-22T14:30+01:00"),
    (FRIDAY, "heute um 17 Uhr", "2026-11-20T17:00+01:00"),
    (FRIDAY, "heute abend", "2026-11-20T18:00+01:00"),
    (FRIDAY, "um 18 Uhr", "2026-11-20T18:00+01:00"),
    (FRIDAY, "um 10", "2026-11-21T10:00+01:00"),
    (FRIDAY, "abends um 8", "2026-11-20T20:00+01:00"),
    (FRIDAY, "um halb zehn", "2026-11-21T09:30+01:00"),
    (FRIDAY, "morgen um viertel nach acht", "2026-11-21T08:15+01:00"),
    (FRIDAY, "in zwei Stunden", "2026-11-20T17:00+01:00"),
    (FRIDAY, "in 30 Minuten", "2026-11-20T15:30+01:00"),
    (FRIDAY, "in einer halben Stunde", "2026-11-20T15:30+01:00"),
    (FRIDAY, "in einer Stunde", "2026-11-20T16:00+01:00"),
    (FRIDAY, "in drei Tagen", "2026-11-23T15:00+01:00"),
    (FRIDAY, "in 2 Wochen", "2026-12-04T15:00+01:00"),
    (FRIDAY, "am Montag", "2026-11-23T09:00+01:00"),
    (FRIDAY, "Montag um 8", "2026-11-23T08:00+01:00"),
    (FRIDAY, "nächsten Dienstag", "2026-11-24T09:00+01:00"),
    (FRIDAY, "kommenden Mittwoch um 13 Uhr", "2026-11-25T13:00+01:00"),
    (FRIDAY, "Freitag", "2026-11-27T09:00+01:00"),
    (FRIDAY, "Freitag um 17 Uhr", "2026-11-20T17:00+01:00"),
    (FRIDAY, "am Sonntag nachmittags", "2026-11-22T15:00+01:00"),
    (FRIDAY, "nächste Woche", "2026-11-23T09:00+01:00"),
    (FRIDAY, "Ende der Woche", "2026-11-20T17:00+01:00"),
    (FRIDAY, "Ende des Monats", "2026-11-30T17:00+01:00"),
    (FRIDAY, "Ende des Monats um 10 Uhr", "2026-11-30T10:00+01:00"),
    (FRIDAY, "am 3.12.", "2026-12-03T09:00+01:00"),
    (FRIDAY, "3.12.2026 um 11:15", "2026-12-03T11:15+01:00"),
    (FRIDAY, "am 3. Dezember", "2026-12-03T09:00+01:00"),
    (FRIDAY, "2026-12-01", "2026-12-01T09:00+01:00"),
    (FRIDAY, "am 5.1.", "2027-01-05T09:00+01:00"),
    (FRIDAY, "24. Dezember um 18 Uhr", "2026-12-24T18:00+01:00"),
    # Summer time: the wall clock of the person counts, a duration is exact.
    (SPRING, "Sonntag um 9", "2027-03-28T09:00+02:00"),
    (SPRING_NIGHT, "in zwei Stunden", "2027-03-28T04:30+02:00"),
    (AUTUMN, "morgen um 9", "2027-10-31T09:00+01:00"),
    (AUTUMN, "in einem Tag", "2027-10-31T15:00+01:00"),
]


@pytest.mark.req("FA-24")
def test_the_table_holds_forty_expressions() -> None:
    assert len(TABLE) == 40  # noqa: PLR2004
    assert len({(now, text.lower()) for now, text, _ in TABLE}) == 40  # noqa: PLR2004


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(("now", "text", "expected"), TABLE)
def test_forty_of_forty_expressions_resolve_to_the_expected_moment(
    now: datetime, text: str, expected: str
) -> None:
    moment = resolve(text, now=now, zone=BERLIN)
    assert moment is not None, text
    assert moment.tzinfo is UTC
    assert moment.astimezone(BERLIN).isoformat(timespec="minutes") == expected


UNRESOLVED = [
    (FRIDAY, ""),
    (FRIDAY, "irgendwann"),
    (FRIDAY, "bald"),
    (FRIDAY, "morgen um 25 Uhr"),
    (FRIDAY, "um 9:75"),
    (FRIDAY, "am 31.2."),
    (FRIDAY, "am Blumentag"),
    (FRIDAY, "in fünf"),
    (FRIDAY, "morgen oder übermorgen"),
    (FRIDAY, "Montag um 9 und Dienstag um 10"),
    (FRIDAY, "x" * 300),
    # 02:30 does not exist on 28 March 2027 in Berlin.
    (SPRING, "Sonntag um halb drei"),
    # 02:30 exists twice on 31 October 2027: which one is not guessed.
    (AUTUMN, "morgen um halb drei"),
    # An hour that does not fit the part of the day is asked, not bent.
    (FRIDAY, "um 12 abends"),
    (FRIDAY, "morgen früh um 18 Uhr"),
    (FRIDAY, "morgens um 20"),
    # "halb eins" is 00:30 or 12:30: asked, not guessed.
    (FRIDAY, "halb eins"),
    (FRIDAY, "um viertel vor eins"),
]


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(("now", "text"), UNRESOLVED)
def test_an_expression_that_cannot_be_resolved_gives_no_moment(now: datetime, text: str) -> None:
    assert resolve(text, now=now, zone=BERLIN) is None


@pytest.mark.req("FA-24")
def test_an_explicit_moment_in_the_past_is_resolved_and_left_to_the_caller() -> None:
    moment = resolve("heute um 9 Uhr", now=FRIDAY, zone=BERLIN)
    assert moment is not None
    assert moment < FRIDAY


@pytest.mark.req("FA-24")
def test_a_naive_clock_is_refused() -> None:
    with pytest.raises(ValueError, match="aware"):
        resolve("morgen", now=datetime(2026, 11, 20, 15, 0), zone=BERLIN)  # noqa: DTZ001


# Saturday and Sunday after the Friday of ASS-13-A1.
SATURDAY = datetime(2026, 11, 21, 14, 0, tzinfo=UTC)
SUNDAY = datetime(2026, 11, 22, 14, 0, tzinfo=UTC)


@pytest.mark.req("FA-24")
@pytest.mark.parametrize("now", [SATURDAY, SUNDAY])
def test_end_of_week_at_the_weekend_is_the_coming_friday(now: datetime) -> None:
    moment = resolve("Ende der Woche", now=now, zone=BERLIN)
    assert moment is not None
    assert moment.astimezone(BERLIN).isoformat(timespec="minutes") == "2026-11-27T17:00+01:00"


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("morgen um 12 mittags", "2026-11-21T12:00+01:00"),
        ("morgen abends um 20 Uhr", "2026-11-21T20:00+01:00"),
        ("morgen früh um 7", "2026-11-21T07:00+01:00"),
        ("morgen um halb zwei", "2026-11-21T01:30+01:00"),
    ],
)
def test_an_hour_that_fits_the_part_of_the_day_is_kept(text: str, expected: str) -> None:
    moment = resolve(text, now=FRIDAY, zone=BERLIN)
    assert moment is not None
    assert moment.astimezone(BERLIN).isoformat(timespec="minutes") == expected


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("tomorrow at 9", "2026-11-21T09:00+01:00"),
        ("Tomorrow at 9:30", "2026-11-21T09:30+01:00"),
        ("at 9 tomorrow", "2026-11-21T09:00+01:00"),
        ("tomorrow", "2026-11-21T09:00+01:00"),
        ("today at 17:00", "2026-11-20T17:00+01:00"),
        ("at 18:15", "2026-11-20T18:15+01:00"),
        ("on Monday at 8", "2026-11-23T08:00+01:00"),
        ("Friday at 17", "2026-11-20T17:00+01:00"),
        ("next Tuesday", "2026-11-24T09:00+01:00"),
        ("tomorrow at 5 pm", "2026-11-21T17:00+01:00"),
        ("tomorrow at 5:30 p.m", "2026-11-21T17:30+01:00"),
        ("tomorrow 5pm", "2026-11-21T17:00+01:00"),
        ("tomorrow at 9 am", "2026-11-21T09:00+01:00"),
        ("tomorrow at 12 am", "2026-11-21T00:00+01:00"),
        ("tomorrow at 12 pm", "2026-11-21T12:00+01:00"),
        ("tomorrow evening at 8", "2026-11-21T20:00+01:00"),
        ("tomorrow at 8 in the evening", "2026-11-21T20:00+01:00"),
        ("tomorrow morning", "2026-11-21T08:00+01:00"),
        ("tomorrow morning at 7", "2026-11-21T07:00+01:00"),
        ("in 30 minutes", "2026-11-20T15:30+01:00"),
        ("in an hour", "2026-11-20T16:00+01:00"),
        ("in 2 hours", "2026-11-20T17:00+01:00"),
        ("in 3 days", "2026-11-23T15:00+01:00"),
        # German stays German: this "am" belongs to the day.
        ("um 9 am Montag", "2026-11-23T09:00+01:00"),
        ("9:30 am Montag", "2026-11-23T09:30+01:00"),
    ],
)
def test_the_english_forms_the_window_offers_are_read(text: str, expected: str) -> None:
    moment = resolve(text, now=FRIDAY, zone=BERLIN)
    assert moment is not None, text
    assert moment.astimezone(BERLIN).isoformat(timespec="minutes") == expected


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    "text",
    ["tomorrow at 25", "at 13 pm", "in the office", "some day", "tomorrow morning at 5 pm"],
)
def test_an_english_expression_that_is_not_clear_gives_no_moment(text: str) -> None:
    assert resolve(text, now=FRIDAY, zone=BERLIN) is None
