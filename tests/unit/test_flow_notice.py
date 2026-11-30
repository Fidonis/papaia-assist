"""The pure part of taking a notification of papaia Flow (ADR 0034)."""

from __future__ import annotations

import pytest

from app.core.audience import Member, Room, room_profile
from app.core.content import DataClass
from app.core.flow_notice import (
    NoticeError,
    console_origin,
    may_show,
    parse,
    window_profile,
)

ANNA = "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"


def _envelope(**data: object) -> dict[str, object]:
    return {
        "specversion": "1.0",
        "id": "flow-notification-1",
        "source": "https://flow.example.org/notifications",
        "type": "flow.notification",
        "data": {"person": ANNA, "title": "Angebot 4711", **data},
    }


@pytest.mark.req("AR-03")
def test_a_notice_is_foreign_content_of_unknown_class() -> None:
    notice = parse(_envelope(), console="https://flow.example.org")
    content = notice.content()
    assert content.trusted is False
    assert content.data_class is DataClass.highest()
    assert content.origin is not None
    assert (content.origin.source, content.origin.message) == ("flow", "flow-notification-1")


@pytest.mark.req("SE-10", "SE-14")
def test_the_audience_rule_lets_a_notice_into_the_window_of_its_person_only() -> None:
    notice = parse(_envelope(), console="")
    assert may_show(window_profile("web:" + ANNA, ANNA), notice).allowed
    # A room of a channel outside the house, or one with a second member, is refused.
    anna, ben = (Member(m, frozenset({"staff"}), linked=True) for m in (ANNA, "ben"))
    outside = Room("!dm:example", (anna,), DataClass.highest(), 0, third_party_channel=True)
    decision = may_show(room_profile(outside, frozenset({"staff"})), notice)
    assert (decision.allowed, decision.reason) == (False, "data_class")
    group = Room("!team:example", (anna, ben), DataClass.highest(), 0, third_party_channel=False)
    assert may_show(room_profile(group, frozenset({"staff"})), notice).reason == "audience"
    stale = Room("web:" + ANNA, (anna,), DataClass.highest(), 301, third_party_channel=False)
    assert may_show(room_profile(stale, frozenset()), notice).reason == "member_list_stale"


@pytest.mark.req("OP-09")
@pytest.mark.parametrize(
    ("given", "origin"),
    [
        ("", ""),
        ("https://flow.example.org", "https://flow.example.org"),
        ("https://Flow.Example.org/", "https://flow.example.org"),
        ("https://flow.example.org:8443", "https://flow.example.org:8443"),
    ],
)
def test_the_console_is_named_by_its_origin(given: str, origin: str) -> None:
    assert console_origin(given) == origin


@pytest.mark.req("OP-09")
@pytest.mark.parametrize(
    "given",
    ["flow.example.org", "ftp://flow.example.org", "https://u@flow.example.org", "https://x/path"],
)
def test_a_console_address_that_is_no_origin_is_refused(given: str) -> None:
    with pytest.raises(ValueError, match="origin"):
        console_origin(given)


@pytest.mark.req("AR-02")
def test_an_envelope_without_its_fields_is_refused() -> None:
    with pytest.raises(NoticeError) as caught:
        parse({"specversion": "1.0", "id": "x", "type": "flow.notification"}, console="")
    assert caught.value.code == "ASSIST-NOTICE-ENVELOPE"
