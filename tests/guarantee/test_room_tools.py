"""L3 in a room: tools see only what the room profile allows (SE-11, SE-12, SE-14)."""

from __future__ import annotations

import random

import pytest

from app.core.audience import Member, Room, Source, room_profile
from app.core.content import DataClass
from app.core.room_tools import RoomToolRunner

ROLES = ("vertrieb", "einkauf", "hr", "gf", "lager")


def _case(seed: int) -> tuple[Room, list[Source], frozenset[str]]:
    rng = random.Random(seed)
    members = []
    for i in range(rng.randint(1, 6)):
        roles = frozenset(rng.sample(ROLES, rng.randint(0, 3)))
        members.append(Member(f"p{i}", roles, linked=rng.random() > 0.1))  # noqa: PLR2004
    room = Room(
        "!r",
        tuple(members),
        rng.choice(list(DataClass)),
        rng.choice((10, 100, 400)),
        rng.random() < 0.3,
    )  # noqa: PLR2004
    sources = [
        Source(
            f"s{j}",
            frozenset(rng.sample(ROLES, rng.randint(0, 2))),
            frozenset({"personal"}) if rng.random() < 0.1 else frozenset(),  # noqa: PLR2004
            rng.choice([*DataClass, None]),
        )
        for j in range(8)
    ]
    asker_roles = frozenset(ROLES)  # the asker has every role: it must never matter
    return room, sources, asker_roles


@pytest.mark.req("SE-11", "SE-14")
@pytest.mark.parametrize("seed", range(500))
def test_no_source_outside_the_room_profile_reaches_the_model(seed: int) -> None:
    room, sources, asker_roles = _case(seed)
    mandate = frozenset(ROLES)
    profile = room_profile(room, mandate)
    runner = RoomToolRunner(profile)
    context = runner.call_all(
        sources, fetch=lambda s: f"content of {s.id}", asker_roles=asker_roles
    )
    for s in sources:
        cls = s.data_class if s.data_class is not None else DataClass.highest()
        external_ok = not profile.external or (not s.roles and cls is DataClass.PUBLIC)
        allowed = (
            not profile.stale
            and external_ok
            and s.roles <= profile.roles
            and not s.marks
            and cls <= profile.data_class_ceiling
        )
        assert (f"content of {s.id}" in context.split("\n")) is allowed
    assert len(runner.log) == len(sources)
    assert all(entry["profile"] == runner.profile_digest for entry in runner.log)
    assert all("content" not in str(entry) for entry in runner.log)


@pytest.mark.req("SE-12")
def test_room_reply_is_the_same_whether_content_exists_or_not() -> None:
    room = Room("!r", (Member("p0", frozenset(), True),), DataClass.INTERNAL, 10, False)
    p = room_profile(room, frozenset(ROLES))
    secret = Source("s-hr", frozenset({"hr"}), frozenset(), DataClass.CONFIDENTIAL)
    with_content = RoomToolRunner(p).reply_for_denied(
        [secret], content_exists=True, has_personal_assistant=True
    )
    without = RoomToolRunner(p).reply_for_denied(
        [secret], content_exists=False, has_personal_assistant=True
    )
    assert with_content == without
