"""Retention periods and the deletion run with a virtual clock (DS-05, DS-03, DS-11)."""

from __future__ import annotations

import pytest

from app.core.retention import DEFAULTS, Item, Retention, RetentionError

DAY = 86400.0
T0 = 1_800_000_000.0


def items() -> list[Item]:
    return [
        Item("case", "anna", T0),
        Item("journal", "anna", T0),
        Item("extract", "anna", T0),
        Item("event", "anna", T0),
        Item("access_log", "anna", T0),
        Item("memory", "anna", T0, expires_at=T0 + 200 * DAY),
        Item("memory", "anna", T0),
        Item("case", "ben", T0),
    ]


@pytest.mark.req("DS-05")
def test_default_periods() -> None:
    assert DEFAULTS == {
        "case": 90,
        "journal": 30,
        "extract": 30,
        "event": 30,
        "access_log": 90,
        "memory": None,
    }


@pytest.mark.req("DS-05", "DS-11")
@pytest.mark.parametrize(
    ("day", "left"),
    [
        (29, {"case", "journal", "extract", "event", "access_log", "memory"}),
        (31, {"case", "access_log", "memory"}),
        (91, {"memory"}),
        (201, {"memory"}),
    ],
)
def test_deletion_run_with_virtual_clock(day: int, left: set[str]) -> None:
    r = Retention()
    kept = r.sweep(items(), now=T0 + day * DAY)
    assert {i.kind for i in kept if i.person == "anna"} == left


@pytest.mark.req("DS-05")
def test_memory_entry_lives_until_its_expiry_or_deletion() -> None:
    kept = Retention().sweep(items(), now=T0 + 201 * DAY)
    mem = [i for i in kept if i.kind == "memory"]
    assert len(mem) == 1 and mem[0].expires_at is None


@pytest.mark.req("DS-05")
def test_periods_are_settings_but_never_longer_than_the_ceiling() -> None:
    r = Retention(periods={"case": 30})
    assert {i.kind for i in r.sweep(items(), now=T0 + 31 * DAY) if i.person == "ben"} == set()
    with pytest.raises(RetentionError):
        Retention(periods={"case": 400})
    with pytest.raises(RetentionError):
        Retention(periods={"unknown": 3})


@pytest.mark.req("DS-03")
def test_switching_off_deletes_the_persons_content_at_the_next_run() -> None:
    r = Retention()
    r.switched_off("anna", at=T0 + DAY)
    kept = r.sweep(items(), now=T0 + 2 * DAY)
    assert {i.person for i in kept} == {"ben"}
    assert r.log[-1] == {"person": "anna", "deleted": 7, "reason": "switched_off"}


@pytest.mark.req("DS-03")
def test_switching_on_again_does_not_bring_anything_back() -> None:
    r = Retention()
    r.switched_off("anna", at=T0)
    kept = r.sweep(items(), now=T0 + 1)
    r.switched_on("anna")
    assert {i.person for i in r.sweep(kept, now=T0 + 2)} == {"ben"}
