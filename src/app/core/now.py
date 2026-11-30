"""The clock of reminders and the due service, with a test clock for the test profile only.

`ASSIST_TEST_CLOCK` (ISO time in UTC, `...Z`) starts the clock at that moment
and lets it run on (ASS-14-A4). The product image sets `ASSIST_BUILD=release`;
there the variable stops the start, so a released installation never runs on
a clock other than the real one.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta

TEST_CLOCK = "ASSIST_TEST_CLOCK"
RELEASE = "release"


def real() -> datetime:
    return datetime.now(UTC)


def clock_from_env(
    env: Mapping[str, str], *, monotonic: Callable[[], float] = time.monotonic
) -> Callable[[], datetime]:
    raw = env.get("ASSIST_TEST_CLOCK", "")
    if not raw:
        return real
    if env.get("ASSIST_BUILD") == RELEASE:
        raise SystemExit(f"{TEST_CLOCK} is not allowed in the product image")
    try:
        start = datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise SystemExit(f"{TEST_CLOCK} must be a UTC time like 2026-11-20T14:00:00Z") from None
    origin = monotonic()

    def test_clock() -> datetime:
        return start + timedelta(seconds=monotonic() - origin)

    return test_clock
