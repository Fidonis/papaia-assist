"""Quiet hours, interruption budget and proactive levels (FA-07, FA-62, FA-63, FA-65, DS-11)."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.core.attention import (
    BEHAVIOUR,
    EVENT_KINDS,
    Attention,
    Event,
    PersonAttention,
)
from app.core.content import DataClass

BERLIN = ZoneInfo("Europe/Berlin")


def at(h: int, m: int = 0, day: int = 18) -> float:
    return datetime(2026, 11, day, h, m, tzinfo=BERLIN).astimezone(UTC).timestamp()


def person(**kw: object) -> PersonAttention:
    base: dict[str, object] = {
        "person": "anna",
        "zone": BERLIN,
        "work": ((8, 0), (17, 0)),
        "channel": "matrix",
        "channel_ceiling": DataClass.CONFIDENTIAL,
    }
    base.update(kw)
    return PersonAttention(**base)  # type: ignore[arg-type]


def ev(
    kind: str = "deadline", sender: str = "x@kunde.example", dc: DataClass = DataClass.INTERNAL
) -> Event:
    return Event(
        kind=kind,
        sender=sender,
        data_class=dc,
        ref="mail:42",
        summary="Frist 20.11.",
        proposal="Erinnerung am 19.11. um 9 Uhr",
    )


@pytest.mark.req("FA-62")
def test_default_level_is_one() -> None:
    p = person()
    assert all(p.level(k) == 1 for k in EVENT_KINDS)


@pytest.mark.req("FA-62")
@pytest.mark.parametrize("kind", EVENT_KINDS)
@pytest.mark.parametrize("level", range(5))
def test_each_level_and_kind_gives_exactly_its_behaviour(kind: str, level: int) -> None:
    """T-62."""
    p = person(org_ceiling=4)
    p.set_level(kind, level, by="anna")
    out = Attention().handle(p, ev(kind), now=at(10))
    assert out.behaviour == BEHAVIOUR[level]
    assert out.prepared is (level >= 3)  # noqa: PLR2004
    assert out.acted is (level == 4)  # noqa: PLR2004
    assert (out.undo_until is not None) is (level == 4)  # noqa: PLR2004
    assert out.interrupts is (level >= 2)  # noqa: PLR2004


@pytest.mark.req("FA-62", "DS-11")
def test_organisation_ceiling_limits_and_only_the_person_switches() -> None:
    p = person(org_ceiling=2)
    p.set_level("deadline", 4, by="anna")
    assert p.level("deadline") == 2
    with pytest.raises(PermissionError):
        p.set_level("deadline", 3, by="admin")


@pytest.mark.req("FA-07")
def test_quiet_hours_hold_back_unsolicited_messages() -> None:
    p = person()
    p.set_level("deadline", 2, by="anna")
    a = Attention()
    night = a.handle(p, ev(), now=at(21))
    assert night.behaviour == "digest"
    assert not night.interrupts
    weekend = a.handle(p, ev(), now=at(10, day=21))  # Saturday
    assert not weekend.interrupts


@pytest.mark.req("FA-07", "FA-65")
def test_budget_of_three_per_day_then_digest_also_in_proactive_mode() -> None:
    p = person()
    p.set_level("deadline", 2, by="anna")
    a = Attention()
    outs = [a.handle(p, ev(), now=at(9, i)) for i in range(5)]
    assert [o.interrupts for o in outs] == [True, True, True, False, False]
    assert len(a.digest_for("anna")) == 2
    nxt = a.handle(p, ev(), now=at(9, day=19))
    assert nxt.interrupts


@pytest.mark.req("FA-65")
def test_mute_per_kind_and_sender() -> None:
    p = person()
    p.set_level("deadline", 2, by="anna")
    p.mute(kind="deadline")
    assert Attention().handle(p, ev(), now=at(10)).behaviour == "ignore"
    q = person()
    q.set_level("deadline", 2, by="anna")
    q.mute(sender="x@kunde.example")
    assert Attention().handle(q, ev(), now=at(10)).behaviour == "ignore"
    assert Attention().handle(q, ev(sender="y@kunde.example"), now=at(10)).interrupts


@pytest.mark.req("FA-63", "FA-64")
def test_question_names_what_where_and_exact_values() -> None:
    p = person()
    p.set_level("deadline", 2, by="anna")
    out = Attention().handle(p, ev(), now=at(10))
    assert out.message is not None
    assert out.message.channel == "matrix"
    assert out.message.fields == {
        "recognised": "Frist 20.11.",
        "source": "mail:42",
        "proposal": "Erinnerung am 19.11. um 9 Uhr",
    }


@pytest.mark.req("FA-63")
def test_confidential_event_in_third_party_channel_gives_only_a_pointer() -> None:
    p = person(channel="teams", channel_ceiling=DataClass.INTERNAL)
    p.set_level("deadline", 2, by="anna")
    out = Attention().handle(p, ev(dc=DataClass.CONFIDENTIAL), now=at(10))
    assert out.message is not None
    assert out.message.fields == {"pointer": "workspace"}
    assert "Frist" not in repr(out.message)


@pytest.mark.req("FA-64")
def test_no_answer_means_nothing_happens_and_it_moves_to_the_digest() -> None:
    p = person()
    p.set_level("deadline", 3, by="anna")
    a = Attention()
    out = a.handle(p, ev(), now=at(10))
    assert not out.acted
    a.expire_unanswered("anna", now=at(18))
    assert [e.ref for e in a.digest_for("anna")] == ["mail:42"]


@pytest.mark.req("DS-11")
def test_recognised_events_are_visible_only_to_the_person() -> None:
    a = Attention()
    p = person()
    a.handle(p, ev(), now=at(10))
    assert a.digest_for("anna", viewer="anna")
    with pytest.raises(PermissionError):
        a.digest_for("anna", viewer="ben")
