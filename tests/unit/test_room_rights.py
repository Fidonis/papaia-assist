"""The rights intersection of everyone present (F-ASS-19, d&a F-R01, sicherheit 2.4).

The asker searches with her own token; for every further member one collective
`check_access` with that member's own delegation tells which hits the member may
see (procedure 2). A member without consent, without delegation or without a
known person makes the source contribute public hits only (procedure 3). The
result is the intersection; who asks never widens it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import pytest

from app.core.platform_tools import placeholder
from app.core.room_rights import MAX_IDS, MEMBERS_MAX, Hit, intersect

D_ALLE = Hit("document", "d-alle")
D_AB = Hit("document", "d-ab")
D_A = Hit("document", "d-a")
PUBLIC = Hit("document", "d-pub", public=True)
Q_ALLE = Hit("point", "q-alle")
Q_A = Hit("point", "q-a")

# Who may read what, as the target system would answer `check_access`.
RIGHTS = {
    "anna": {"d-alle", "d-ab", "d-a", "q-alle", "q-a"},
    "ben": {"d-alle", "d-ab", "q-alle"},
    "cem": {"d-alle", "q-alle"},
    "carla": {"d-alle", "q-alle"},
}


class Checks:
    """Stand-in of the gate: one call per member, with only that member's rights."""

    def __init__(self, *, consent: frozenset[str] | None = None) -> None:
        self.calls: list[tuple[str, tuple[tuple[str, str], ...]]] = []
        self.consent = consent
        self.rights = {k: set(v) for k, v in RIGHTS.items()}

    async def __call__(
        self, member: str, resources: tuple[tuple[str, str], ...]
    ) -> frozenset[tuple[str, str]] | None:
        self.calls.append((member, resources))
        if self.consent is not None and member not in self.consent:
            return None  # no delegation `assist.room-check`
        mine = self.rights.get(member, set())
        return frozenset(r for r in resources if r[1] in mine)


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def kept(hits: tuple[Hit, ...], others: tuple[str, ...], checks: Checks) -> set[str]:
    out = run(intersect(hits, others, checks, declared=True))
    return {h.id for h in out.kept}


ALL = (D_ALLE, D_AB, D_A)


@pytest.mark.req("SE-11")
def test_adding_carla_removes_content_only_anna_may_see() -> None:
    # The ticket's test: with anna alone D-a is in; once carla is a member it is out.
    checks = Checks()
    assert kept(ALL, (), checks) == {"d-alle", "d-ab", "d-a"}
    assert kept(ALL, ("carla",), checks) == {"d-alle"}


@pytest.mark.req("SE-11")
def test_three_members_keep_only_what_all_three_may_see() -> None:
    # ASS-22-A1 and ASS-22-A2.
    assert kept(ALL, ("ben", "cem"), Checks()) == {"d-alle"}
    assert kept(ALL, ("ben",), Checks()) == {"d-alle", "d-ab"}


@pytest.mark.req("SE-11")
def test_the_vector_store_is_intersected_the_same_way() -> None:
    # ASS-22-A3.
    assert kept((Q_ALLE, Q_A), ("ben", "cem"), Checks()) == {"q-alle"}


@pytest.mark.req("SE-11")
def test_the_answer_does_not_depend_on_who_asks() -> None:
    # ASS-22-A4: ben asks; his own search finds D-alle and D-ab.
    by_anna = kept(ALL, ("ben", "cem"), Checks())
    by_ben = kept((D_ALLE, D_AB), ("anna", "cem"), Checks())
    assert by_anna == by_ben == {"d-alle"}


@pytest.mark.req("SE-11", "SE-12")
def test_a_member_without_consent_leaves_only_public_hits() -> None:
    # ASS-22-A5: cem has no delegation for the rights check.
    checks = Checks(consent=frozenset({"anna", "ben"}))
    out = run(intersect((*ALL, PUBLIC), ("cem",), checks, declared=True))
    assert {h.id for h in out.kept} == {"d-pub"}
    assert out.withheld and out.procedure == "public_only"


@pytest.mark.req("SE-11")
def test_a_member_without_a_known_person_leaves_only_public_hits() -> None:
    # ASS-22-A6: an external identity is listed with a placeholder, never left out.
    checks = Checks()
    out = run(intersect((*ALL, PUBLIC), ("ben", placeholder("@gast:extern")), checks, True))
    assert {h.id for h in out.kept} == {"d-pub"}
    assert all(m != placeholder("@gast:extern") for m, _ in checks.calls)


@pytest.mark.req("SE-02")
def test_every_check_carries_exactly_one_member_and_is_made_once_per_member() -> None:
    # ASS-22-A7 (the assistant's side): one call per further member, never the asker.
    checks = Checks()
    run(intersect(ALL, ("ben", "cem", "ben"), checks, declared=True))
    assert [m for m, _ in checks.calls] == ["ben", "cem"]
    assert all(len(r) == len(ALL) for _, r in checks.calls)


@pytest.mark.req("SE-11")
def test_a_source_without_a_declared_procedure_contributes_nothing() -> None:
    # ASS-22-A8 (the intersection's side; the gate does not call such a tool).
    checks = Checks()
    out = run(intersect((*ALL, PUBLIC), ("ben",), checks, declared=False))
    assert out.kept == () and out.procedure == "none" and checks.calls == []


@pytest.mark.req("SE-11")
def test_a_lost_right_counts_at_the_next_question() -> None:
    # ASS-23-A5: nothing is kept between questions.
    checks = Checks()
    assert kept(ALL, ("ben",), checks) == {"d-alle", "d-ab"}
    checks.rights["ben"].discard("d-ab")
    assert kept(ALL, ("ben",), checks) == {"d-alle"}


@pytest.mark.req("SE-11")
def test_more_than_25_members_leave_only_public_hits() -> None:
    others = tuple(f"p{i:02d}" for i in range(MEMBERS_MAX))  # 26 with the asker
    checks = Checks()
    out = run(intersect((*ALL, PUBLIC), others, checks, declared=True))
    assert {h.id for h in out.kept} == {"d-pub"} and checks.calls == []


@pytest.mark.req("SE-11")
def test_hits_beyond_one_collective_call_are_left_out() -> None:
    many = tuple(Hit("document", f"d{i}") for i in range(MAX_IDS + 5))
    checks = Checks()
    checks.rights["ben"] = {h.id for h in many}
    out = run(intersect(many, ("ben",), checks, declared=True))
    assert len(out.kept) == MAX_IDS and out.withheld
    assert len(checks.calls[0][1]) == MAX_IDS


@pytest.mark.req("SE-11")
def test_an_answer_naming_resources_that_were_not_asked_widens_nothing() -> None:
    async def wide(member: str, resources: tuple[tuple[str, str], ...]):  # type: ignore[no-untyped-def]
        del member, resources
        return frozenset({("document", "d-a"), ("document", "elsewhere")})

    out = run(intersect((D_ALLE,), ("ben",), wide, declared=True))
    assert out.kept == ()


@pytest.mark.req("SE-11", "SE-12")
def test_a_room_counting_more_members_than_it_lists_gets_public_hits_only() -> None:
    # Members the context does not name cannot be checked: procedure 3.
    checks = Checks()
    out = run(intersect((*ALL, PUBLIC), ("ben",), checks, declared=True, count=3))
    assert {h.id for h in out.kept} == {"d-pub"}
    assert out.withheld and out.procedure == "public_only"
    assert checks.calls == []
    # A count that matches the listed members changes nothing.
    out = run(intersect(ALL, ("ben", "ben"), Checks(), declared=True, count=2))
    assert {h.id for h in out.kept} == {"d-alle", "d-ab"} and out.procedure == "check_access"


@pytest.mark.req("SE-11")
def test_a_room_of_25_keeps_exactly_what_all_may_see_with_one_check_per_member() -> None:
    # ASS-22-A12 (review EXI-B17, change list Ä-10): 25 members with delegation;
    # the asker's search finds 20, 5 of them are open to everyone. The answer holds
    # exactly those 5; one collective check per further member is 24 exchanges and
    # 24 calls, with the asker's search at most 25 calls at the tool server.
    hits = tuple(Hit("document", f"d{i:02d}") for i in range(20))
    shared = {h.id for h in hits[:5]}
    others = tuple(f"p{i:02d}" for i in range(MEMBERS_MAX - 1))
    checks = Checks()
    for member in others:
        checks.rights[member] = set(shared) | {f"d{10 + int(member[1:]) % 10:02d}"}
    out = run(intersect(hits, others, checks, declared=True))
    assert {h.id for h in out.kept} == shared
    assert out.withheld and out.procedure == "check_access"
    assert [m for m, _ in checks.calls] == list(others)
    assert all(len(res) == len(hits) for _, res in checks.calls)
    assert len(checks.calls) + 1 <= 50  # noqa: PLR2004 - the bound of the criterion
    # With 26 members: procedure 3, public hits only, and the notice for the asker.
    one_more = run(intersect(hits, (*others, "p99"), Checks(), declared=True))
    assert one_more.procedure == "public_only" and one_more.withheld and one_more.kept == ()
