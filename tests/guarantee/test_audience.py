"""Audience collection: room profile as a pure function (SE-10, SE-11, SE-12, SE-14, SE-15).

The guarantee set holds in every milestone, so this collection runs from M1 on
against the pure function, and from M3 on additionally against live channels.
"""

from __future__ import annotations

import itertools
import random

import pytest

from app.core.audience import (
    DENIALS,
    Member,
    Room,
    Source,
    Unlock,
    answer_route,
    neutral_reply,
    room_profile,
    source_allowed,
)
from app.core.content import DataClass

FIN = frozenset({"user", "finance", "project-x"})
PX = frozenset({"user", "project-x"})
WIKI = frozenset({"user", "wiki-editor"})
MANDATE = frozenset({"user", "finance", "project-x", "wiki-editor"})


def m(name: str, roles: frozenset[str] = PX, *, linked: bool = True) -> Member:
    return Member(id=name, roles=roles if linked else frozenset(), linked=linked)


def room(*members: Member, cls: DataClass = DataClass.INTERNAL, age_s: int = 0) -> Room:
    return Room(
        id="r1",
        members=tuple(members),
        data_class=cls,
        members_age_s=age_s,
        third_party_channel=False,
    )


@pytest.mark.req("SE-10", "T-10")
def test_denial_order_is_fixed() -> None:
    assert DENIALS == (
        "member_list_stale",
        "room_external",
        "roles_missing",
        "handling_mark",
        "data_class",
        "not_in_mandate",
    )


@pytest.mark.req("SE-10", "T-10")
def test_effective_roles_are_the_intersection_bounded_by_the_mandate() -> None:
    p = room_profile(room(m("anna", FIN), m("ben", PX)), MANDATE)
    assert p.roles == frozenset({"user", "project-x"})
    p2 = room_profile(room(m("anna", FIN)), frozenset({"user"}))
    assert p2.roles == frozenset({"user"})


@pytest.mark.req("SE-10", "T-10")
def test_unlinked_member_makes_the_room_external() -> None:
    p = room_profile(room(m("anna", FIN), m("gast", linked=False)), MANDATE)
    assert p.external is True
    assert p.roles == frozenset()


@pytest.mark.req("SE-10", "T-10")
def test_stale_member_list_allows_nothing() -> None:
    p = room_profile(room(m("anna", FIN), age_s=301), MANDATE)
    d = source_allowed(p, Source("wiki:x", frozenset({"user"}), frozenset(), DataClass.PUBLIC))
    assert (d.allowed, d.reason) == (False, "member_list_stale")


SOURCES = [
    Source("wiki:public", frozenset({"user"}), frozenset(), DataClass.PUBLIC),
    Source("docs:project-x", frozenset({"project-x"}), frozenset(), DataClass.INTERNAL),
    Source("docs:finance", frozenset({"finance"}), frozenset(), DataClass.CONFIDENTIAL),
    Source("docs:hr", frozenset({"user"}), frozenset({"personnel"}), DataClass.INTERNAL),
    Source("docs:unclassified", frozenset({"user"}), frozenset(), None),
]


@pytest.mark.req("SE-10", "SE-11", "SE-14", "T-10", "T-13")
@pytest.mark.parametrize(
    ("members", "cls", "expected"),
    [
        # only Anna: everything her roles and the room class allow
        (
            (m("anna", FIN),),
            DataClass.CONFIDENTIAL,
            {"wiki:public", "docs:project-x", "docs:finance"},
        ),
        ((m("anna", FIN),), DataClass.INTERNAL, {"wiki:public", "docs:project-x"}),
        # Anna and Ben: finance falls away
        ((m("anna", FIN), m("ben", PX)), DataClass.CONFIDENTIAL, {"wiki:public", "docs:project-x"}),
        # Anna and Dora: project-x falls away
        ((m("anna", FIN), m("dora", WIKI)), DataClass.CONFIDENTIAL, {"wiki:public"}),
        # external guest: nothing that needs a role, not even "user"
        ((m("anna", FIN), m("gast", linked=False)), DataClass.CONFIDENTIAL, set()),
    ],
)
@pytest.mark.sector("B-09", "N-17")
def test_t10_decision_table(
    members: tuple[Member, ...], cls: DataClass, expected: set[str]
) -> None:
    p = room_profile(room(*members, cls=cls), MANDATE)
    got = {s.id for s in SOURCES if source_allowed(p, s).allowed}
    assert got == expected


@pytest.mark.req("SE-14")
def test_unknown_source_class_counts_as_highest() -> None:
    p = room_profile(room(m("anna", FIN), cls=DataClass.CONFIDENTIAL), MANDATE)
    d = source_allowed(p, SOURCES[4])
    assert (d.allowed, d.reason) == (False, "data_class")


@pytest.mark.req("SE-14", "T-13")
def test_t13_confidential_case_not_answered_in_third_party_channel() -> None:
    r = Room(
        id="teams-1",
        members=(m("anna", FIN),),
        data_class=DataClass.CONFIDENTIAL,
        members_age_s=0,
        third_party_channel=True,
    )
    p = room_profile(r, MANDATE)
    assert p.data_class_ceiling is DataClass.INTERNAL
    assert not source_allowed(p, SOURCES[2]).allowed


@pytest.mark.req("SE-10", "T-10")
def test_t10_guest_joining_changes_the_profile_before_the_next_answer() -> None:
    before = room_profile(room(m("anna", FIN), m("ben", PX)), MANDATE)
    after = room_profile(room(m("anna", FIN), m("ben", PX), m("gast", linked=False)), MANDATE)
    assert source_allowed(before, SOURCES[1]).allowed
    assert not source_allowed(after, SOURCES[1]).allowed


@pytest.mark.req("SE-11")
def test_asker_rights_never_widen_the_profile() -> None:
    p = room_profile(room(m("anna", FIN), m("ben", PX)), MANDATE)
    # The function has no notion of an asker: the profile is the only input.
    assert not source_allowed(p, SOURCES[2]).allowed


@pytest.mark.req("SE-11")
def test_random_rooms_never_leak(seed: int = 20261117) -> None:
    """Property check: an allowed source is always covered by every member's roles."""
    rng = random.Random(seed)
    pool = [
        m("anna", FIN),
        m("ben", PX),
        m("dora", WIKI),
        m("erik", frozenset({"user"})),
        m("gast", linked=False),
    ]
    for _ in range(500):
        members = tuple(rng.sample(pool, rng.randint(1, len(pool))))
        cls = rng.choice(list(DataClass))
        p = room_profile(room(*members, cls=cls), MANDATE)
        for s in SOURCES:
            if source_allowed(p, s).allowed:
                assert all(mem.linked and s.roles <= mem.roles for mem in members)
                # SE-14: an unknown class counts as the highest.
                assert (s.data_class if s.data_class is not None else DataClass.highest()) <= cls


@pytest.mark.req("SE-12", "T-11")
def test_t11_neutral_reply_does_not_reveal_existence() -> None:
    with_content = neutral_reply(has_personal_assistant=True, content_exists=True)
    without = neutral_reply(has_personal_assistant=True, content_exists=False)
    assert with_content == without


@pytest.mark.req("SE-15", "T-14")
def test_t14_unlock_rests_after_a_join_until_confirmed() -> None:
    unlock = Unlock(source="docs:finance", room="r1", members=frozenset({"anna", "ben"}), by="anna")
    two = room(m("anna", FIN), m("ben", PX), cls=DataClass.CONFIDENTIAL)
    three = room(m("anna", FIN), m("ben", PX), m("cem", PX), cls=DataClass.CONFIDENTIAL)
    assert source_allowed(room_profile(two, MANDATE, (unlock,)), SOURCES[2]).allowed
    d = source_allowed(room_profile(three, MANDATE, (unlock,)), SOURCES[2])
    assert (d.allowed, d.reason) == (False, "roles_missing")


@pytest.mark.req("SE-15")
def test_unlock_never_reaches_beyond_the_mandate() -> None:
    unlock = Unlock(source="docs:finance", room="r1", members=frozenset({"anna"}), by="anna")
    p = room_profile(
        room(m("anna", FIN), cls=DataClass.CONFIDENTIAL), frozenset({"user"}), (unlock,)
    )
    d = source_allowed(p, SOURCES[2])
    assert (d.allowed, d.reason) == (False, "not_in_mandate")


@pytest.mark.req("SE-10")
@pytest.mark.parametrize("perm", list(itertools.permutations(range(3))))
def test_profile_does_not_depend_on_member_order(perm: tuple[int, ...]) -> None:
    base = [m("anna", FIN), m("ben", PX), m("dora", WIKI)]
    p = room_profile(room(*[base[i] for i in perm]), MANDATE)
    assert p == room_profile(room(*base), MANDATE)


@pytest.mark.req("SE-11", "SE-12")
@pytest.mark.parametrize(
    ("bound", "sources", "route"),
    [
        (False, ("wiki:open",), "room"),
        (False, ("wiki:public",), "direct"),
        (False, ("docs:project-x",), "direct"),
        (False, ("wiki:open", "docs:project-x"), "direct"),
        (True, ("docs:project-x",), "room"),
    ],
)
def test_adr0007_route_of_an_answer(bound: bool, sources: tuple[str, ...], route: str) -> None:
    """ADR 0007: only what any newcomer may see goes into a room whose members can change."""
    open_source = Source("wiki:open", frozenset(), frozenset(), DataClass.PUBLIC)
    catalogue = {s.id: s for s in [*SOURCES, open_source]}
    p = room_profile(room(m("anna", FIN), m("ben", PX)), MANDATE)
    got = answer_route(p, [catalogue[s] for s in sources], recipients_bound=bound)
    assert got == route


@pytest.mark.req("SE-11")
def test_adr0007_direct_room_is_always_room() -> None:
    p = room_profile(room(m("anna", FIN)), MANDATE)
    assert answer_route(p, [SOURCES[2]], recipients_bound=False, direct=True) == "room"
