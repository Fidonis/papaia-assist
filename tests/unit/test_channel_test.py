"""The count and the name behind the test message of My area (F-ASS-15, MF-12)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.core.channel_test import LIMIT, WINDOW_S, MemoryChannelTests, card_text, mark
from app.services.main import installation_name

NOW = datetime(2026, 11, 20, 21, 0, tzinfo=UTC)


@pytest.mark.req("FA-63")
def test_three_per_person_within_the_window_then_the_seconds_until_the_oldest_leaves() -> None:
    store = MemoryChannelTests()
    taken = [asyncio.run(store.take("anna", NOW + timedelta(seconds=s))) for s in (0, 30, 90)]
    assert taken == [None] * LIMIT
    assert asyncio.run(store.take("anna", NOW + timedelta(seconds=100))) == WINDOW_S - 100
    assert asyncio.run(store.take("ben", NOW + timedelta(seconds=100))) is None
    # A refused call is not counted: at the end of the window of the first, one more.
    assert asyncio.run(store.take("anna", NOW + timedelta(seconds=WINDOW_S))) is None
    assert asyncio.run(store.take("anna", NOW + timedelta(seconds=WINDOW_S))) == 30  # noqa: PLR2004


@pytest.mark.req("FA-63")
def test_the_wait_is_at_least_one_second() -> None:
    store = MemoryChannelTests()
    for _ in range(LIMIT):
        asyncio.run(store.take("anna", NOW))
    almost = NOW + timedelta(seconds=WINDOW_S - 0.2)
    assert asyncio.run(store.take("anna", almost)) == 1


@pytest.mark.req("AR-10")
def test_the_store_keeps_a_digest_never_the_person() -> None:
    store = MemoryChannelTests()
    asyncio.run(store.take("anna", NOW))
    assert "anna" not in repr(store.__dict__)
    assert mark("anna") != mark("ben") and len(mark("anna")) == 64  # noqa: PLR2004


@pytest.mark.req("NF-11")
def test_the_card_is_the_fixed_sentence_in_both_languages() -> None:
    assert card_text("Café Müller", "de") == "Dies ist eine Testnachricht von Café Müller."
    assert card_text("Café Müller", "en") == "This is a test message from Café Müller."


@pytest.mark.req("FA-63")
@pytest.mark.parametrize(
    ("value", "expected"),
    [("", "papAIa"), ("Café Müller", "Café Müller"), ("x" * 80, "x" * 80)],
)
def test_the_name_of_the_installation_comes_from_the_setting(value: str, expected: str) -> None:
    assert installation_name({"ASSIST_INSTALLATION_NAME": value}) == expected
    assert installation_name({}) == "papAIa"


@pytest.mark.req("FA-63")
@pytest.mark.parametrize("value", ["x" * 81, "Zeile\nzwei", "Tab\there"])
def test_a_name_that_does_not_fit_stops_the_start(value: str) -> None:
    with pytest.raises(SystemExit, match="ASSIST_INSTALLATION_NAME"):
        installation_name({"ASSIST_INSTALLATION_NAME": value})
