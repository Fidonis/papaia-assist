"""Use entries only where the source would be visible (ASS-07, F-A04, ADR 0046).

The selection is a pure function: the checks of the sources are handed in.
A `quelle` entry is used in the direct room only while every source was
found visible at most 60 s ago; a "not allowed" blocks it; a source that
could not be checked keeps it out without blocking it.
"""

from __future__ import annotations

import dataclasses

import pytest

from app.core.content import DataClass
from app.core.memory import (
    BLOCKED,
    PERSONAL,
    PUBLIC,
    ROOM,
    SOURCE,
    MemoryEntry,
    SourceRef,
)
from app.core.memory_select import (
    CHECK_MAX_AGE_S,
    PER_STEP_DEFAULT,
    Check,
    effective_entries,
    key_of,
    revoked,
    to_check,
)

AT = 1_800_000_000
D_A = SourceRef("docs-archive", "document", "d-a", DataClass.CONFIDENTIAL)
D_B = SourceRef("docs-archive", "document", "d-b", DataClass.INTERNAL)


def entry(content: str, label: str = PERSONAL, **kw: object) -> MemoryEntry:
    base = MemoryEntry(
        owner="anna",
        content=content,
        kind="fact",
        origin_room="web:anna",
        origin_message="k1",
        origin_at=AT,
        label=PERSONAL,
        confirmed=True,
        expires_at=AT + 86_400 * 365,
        derived=False,
        created_at=AT,
    )
    if label == SOURCE:
        kw.setdefault("source_refs", (D_A,))
        kw.setdefault("data_class", DataClass.CONFIDENTIAL)
    if label == ROOM:
        kw.setdefault("label_room", "!team")
    return dataclasses.replace(base, label=label, **kw)  # type: ignore[arg-type]


def checks(now: float, **allowed: bool) -> dict[tuple[str, str, str], Check]:
    refs = {"d_a": D_A, "d_b": D_B}
    return {key_of(refs[k]): Check(v, now) for k, v in allowed.items()}


def contents(found: list[tuple[int, MemoryEntry]]) -> list[str]:
    return [e.content for _, e in found]


@pytest.mark.req("FA-54")
def test_a_source_entry_is_used_in_the_direct_room_while_its_source_is_visible() -> None:
    now = AT + 100
    every = [(1, entry("MARKE-G-P")), (2, entry("MARKE-G-DA", SOURCE))]
    found = effective_entries(
        every, room="web:anna", room_is_group=False, checks=checks(now, d_a=True), now=now
    )
    assert sorted(contents(found)) == ["MARKE-G-DA", "MARKE-G-P"]


@pytest.mark.req("FA-54")
def test_source_access_revoked_means_the_entry_is_not_used_and_is_blocked() -> None:
    now = AT + 100
    every = [(1, entry("MARKE-G-P")), (2, entry("MARKE-G-DA", SOURCE))]
    seen = checks(now, d_a=False)
    found = effective_entries(every, room="web:anna", room_is_group=False, checks=seen, now=now)
    assert contents(found) == ["MARKE-G-P"]
    assert revoked(every, seen, now=now) == [2]


@pytest.mark.req("FA-54")
def test_a_check_older_than_60_seconds_is_not_relied_on() -> None:
    every = [(2, entry("MARKE-G-DA", SOURCE))]
    seen = checks(AT, d_a=True)
    at_limit = AT + CHECK_MAX_AGE_S
    assert contents(
        effective_entries(every, room="web:anna", room_is_group=False, checks=seen, now=at_limit)
    ) == ["MARKE-G-DA"]
    assert to_check([e for _, e in every], seen, now=at_limit) == []
    late = at_limit + 1
    assert (
        effective_entries(every, room="web:anna", room_is_group=False, checks=seen, now=late) == []
    )
    assert to_check([e for _, e in every], seen, now=late) == [D_A]
    # A stale "not allowed" does not block either: it is asked again first.
    assert revoked(every, checks(AT, d_a=False), now=late) == []


@pytest.mark.req("FA-54")
def test_a_source_that_was_not_checked_keeps_the_entry_out_without_blocking_it() -> None:
    now = AT + 100
    every = [(2, entry("MARKE-G-AB", SOURCE, source_refs=(D_A, D_B)))]
    # Only one of the two sources answered.
    seen = checks(now, d_a=True)
    assert (
        effective_entries(every, room="web:anna", room_is_group=False, checks=seen, now=now) == []
    )
    assert revoked(every, seen, now=now) == []
    assert to_check([e for _, e in every], seen, now=now) == [D_B]
    # Every source must be visible: one "not allowed" of two blocks it.
    assert revoked(every, checks(now, d_a=True, d_b=False), now=now) == [2]


@pytest.mark.req("FA-54")
def test_a_group_room_never_uses_a_personal_or_a_source_entry() -> None:
    now = AT + 100
    every = [
        (1, entry("MARKE-G-P")),
        (2, entry("MARKE-G-AB", SOURCE)),
        (3, entry("MARKE-R", ROOM)),
        (4, entry("MARKE-O", PUBLIC)),
    ]
    found = effective_entries(
        every, room="!team", room_is_group=True, checks=checks(now, d_a=True), now=now
    )
    assert sorted(contents(found)) == ["MARKE-O", "MARKE-R"]


@pytest.mark.req("FA-54")
def test_blocked_and_deleted_entries_are_never_used_or_checked() -> None:
    now = AT + 100
    every = [
        (1, entry("MARKE-B", SOURCE, state=BLOCKED)),
        (2, entry("MARKE-D", state="geloescht")),
    ]
    seen = checks(now, d_a=True)
    assert (
        effective_entries(every, room="web:anna", room_is_group=False, checks=seen, now=now) == []
    )
    assert to_check([e for _, e in every], {}, now=now) == []
    assert revoked(every, checks(now, d_a=False), now=now) == []


@pytest.mark.req("FA-54")
def test_a_step_uses_at_most_the_set_number_of_entries_newest_first() -> None:
    now = AT + 100
    every = [(i, entry(f"MARKE-{i:02d}", created_at=AT + i)) for i in range(1, 26)]
    found = effective_entries(every, room="web:anna", room_is_group=False, checks={}, now=now)
    assert len(found) == PER_STEP_DEFAULT == 20
    assert contents(found)[0] == "MARKE-25" and "MARKE-05" not in contents(found)
    few = effective_entries(
        every, room="web:anna", room_is_group=False, checks={}, now=now, limit=3
    )
    assert contents(few) == ["MARKE-25", "MARKE-24", "MARKE-23"]
    for wrong in (0, 101):
        with pytest.raises(ValueError, match="entries per step"):
            effective_entries(
                every, room="web:anna", room_is_group=False, checks={}, now=now, limit=wrong
            )


@pytest.mark.req("FA-54")
def test_the_operator_sets_the_number_per_step_within_its_bounds() -> None:
    from app.services.main import memory_per_step  # noqa: PLC0415

    assert memory_per_step({}) == memory_per_step({"ASSIST_MEMORY_PER_STEP": " "}) == 20
    assert memory_per_step({"ASSIST_MEMORY_PER_STEP": "100"}) == 100
    for wrong in ("0", "101", "-1", "zwanzig", "٣"):
        with pytest.raises(SystemExit, match="ASSIST_MEMORY_PER_STEP"):
            memory_per_step({"ASSIST_MEMORY_PER_STEP": wrong})
