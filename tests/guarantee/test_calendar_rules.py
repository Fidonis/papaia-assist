"""Personal calendar rules as structured settings (FA-23) and slot proposals."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.calendar_rules import Busy, CalendarRules, RuleChange, propose_slots, violations
from app.core.clock import holidays_from_profile

BERLIN = ZoneInfo("Europe/Berlin")
HOLIDAYS = holidays_from_profile(["2026-12-25 1. Weihnachtstag", "2026-12-26 2. Weihnachtstag"])


def rules() -> CalendarRules:
    return CalendarRules(
        person="anna",
        zone=BERLIN,
        core=(time(9, 0), time(16, 0)),
        buffer_min=15,
        travel_min=30,
        protected=((0, time(9, 0), time(10, 0)), (4, time(13, 0), time(16, 0))),
    )


def busy_week(rng: random.Random, start: date) -> list[Busy]:
    out = []
    for d in range(7):
        day = start + timedelta(days=d)
        for _ in range(rng.randint(0, 4)):
            h = rng.randint(7, 17)
            s = datetime.combine(day, time(h, rng.choice((0, 30))), BERLIN)
            out.append(
                Busy(
                    s.astimezone(UTC),
                    (s + timedelta(minutes=rng.choice((30, 60, 90)))).astimezone(UTC),
                    onsite=rng.random() < 0.3,
                )
            )  # noqa: PLR2004
    return out


@pytest.mark.req("FA-23", "FA-24")
@pytest.mark.parametrize("seed", range(500))
def test_no_rule_violation_in_500_proposals(seed: int) -> None:
    rng = random.Random(seed)
    start = date(2026, 3, 23) + timedelta(days=rng.randint(0, 280))
    busy = busy_week(rng, start)
    minutes = rng.choice((30, 45, 60, 90))
    onsite = rng.random() < 0.3  # noqa: PLR2004
    slots = propose_slots(
        rules(),
        busy,
        start=start,
        days=7,
        minutes=minutes,
        onsite=onsite,
        holidays=HOLIDAYS,
        count=3,
    )
    assert len(slots) == 3  # noqa: PLR2004
    for s in slots:
        assert violations(rules(), busy, s, onsite=onsite, holidays=HOLIDAYS) == []


@pytest.mark.req("FA-23")
def test_known_violations_are_found() -> None:
    r = rules()
    mon = datetime(2026, 11, 23, 9, 30, tzinfo=BERLIN).astimezone(UTC)  # protected block
    assert "protected" in violations(
        r, [], (mon, mon + timedelta(minutes=30)), onsite=False, holidays=HOLIDAYS
    )
    late = datetime(2026, 11, 24, 15, 30, tzinfo=BERLIN).astimezone(UTC)
    assert "core" in violations(
        r, [], (late, late + timedelta(minutes=60)), onsite=False, holidays=HOLIDAYS
    )
    xmas = datetime(2026, 12, 25, 10, 0, tzinfo=BERLIN).astimezone(UTC)
    assert "holiday" in violations(
        r, [], (xmas, xmas + timedelta(minutes=30)), onsite=False, holidays=HOLIDAYS
    )
    tue = datetime(2026, 11, 24, 11, 0, tzinfo=BERLIN).astimezone(UTC)
    b = [Busy(tue - timedelta(minutes=60), tue - timedelta(minutes=10), onsite=False)]
    assert "buffer" in violations(
        r, b, (tue, tue + timedelta(minutes=30)), onsite=False, holidays=HOLIDAYS
    )
    b2 = [Busy(tue - timedelta(minutes=60), tue - timedelta(minutes=20), onsite=True)]
    assert "travel" in violations(
        r, b2, (tue, tue + timedelta(minutes=30)), onsite=False, holidays=HOLIDAYS
    )


@pytest.mark.req("FA-23")
def test_model_changes_rules_only_through_a_confirmed_proposal() -> None:
    r = rules()
    change = RuleChange(field="buffer_min", value=0, origin="model")
    with pytest.raises(PermissionError):
        r.apply(change, confirmed_by=None)
    with pytest.raises(PermissionError):
        r.apply(change, confirmed_by="ben")
    r.apply(change, confirmed_by="anna")
    assert r.buffer_min == 0
