"""Channel events as signed CloudEvents between provider and core (AR-01, AR-02)."""

from __future__ import annotations

import pytest

from app.channels.codec import (
    SEND_TYPE,
    DirectRoom,
    decode_event,
    decode_send,
    encode_event,
    encode_send,
    send_code,
    signed,
)
from app.channels.contract import ChannelEvent, ContractError
from app.services.inlet import Inlet, InletError

SECRET = "whsec_ZGV2LW9ubHktbWF0cml4LWJyaWRnZS1zZWNyZXQ="
E = ChannelEvent(
    instance="matrix",
    room="!r:x",
    sender_id="@anna:x",
    display_name="Anna",
    kind="message",
    message_id="$1",
    text="Vera, hallo",
    mentions=frozenset({"@vera:x"}),
    direct=True,
)


@pytest.mark.req("AR-01", "AR-02")
def test_event_round_trip_with_room_facts_through_the_inlet() -> None:
    ce = encode_event(
        E,
        source="matrix://dev",
        members=("@anna:x", "@vera:x"),
        dm=DirectRoom("!r:x", ("@anna:x", "@vera:x")),
    )
    body, headers = signed(ce, SECRET, now=1000)
    got = Inlet({"matrix://dev": SECRET}, clock=lambda: 1000).receive(body, headers)
    assert got is not None
    e, members, dm = decode_event(got)
    assert (
        e == E
        and members == ("@anna:x", "@vera:x")
        and dm == DirectRoom("!r:x", ("@anna:x", "@vera:x"))
    )


@pytest.mark.req("AR-02")
def test_tampered_or_foreign_signed_events_are_refused() -> None:
    body, headers = signed(
        encode_event(E, source="matrix://dev", members=(), dm=None), SECRET, now=1000
    )
    with pytest.raises(InletError):
        Inlet({"matrix://dev": SECRET}, clock=lambda: 1000).receive(
            body.replace(b"hallo", b"HALLO"), headers
        )
    other = "whsec_b3RoZXItc2VjcmV0LW9mLWFub3RoZXItc291cmNl"
    with pytest.raises(InletError):
        Inlet({"matrix://dev": other}, clock=lambda: 1000).receive(body, headers)


@pytest.mark.req("AR-01")
def test_event_without_required_fields_is_refused() -> None:
    ce = encode_event(E, source="matrix://dev", members=(), dm=None)
    ce["data"]["sender_id"] = ""
    with pytest.raises(ContractError):
        decode_event(ce)


@pytest.mark.req("FA-06")
def test_send_request_round_trip_keeps_the_key() -> None:
    ce = encode_send("!r:x", "Text", "turn-abc", source="assist-core")
    assert ce["type"] == SEND_TYPE and ce["id"] == "turn-abc"
    assert decode_send(ce) == ("!r:x", "Text", "turn-abc")


@pytest.mark.req("AR-15", "AR-08")
@pytest.mark.parametrize(
    ("code", "read"),
    [
        ("ASSIST-MODEL-BUDGET", "ASSIST-MODEL-BUDGET"),
        ("", ""),
        ("PK-UPSTREAM-001", ""),
        ("ASSIST-<b>", ""),
        ("ASSIST-" + "A" * 80, ""),
    ],
)
def test_a_send_request_carries_a_well_formed_error_code_only(code: str, read: str) -> None:
    ce = encode_send("web:anna", "Text", "k1", source="assist-core", code=code)
    assert ("code" in ce["data"]) is bool(code)
    assert decode_send(ce) == ("web:anna", "Text", "k1")
    assert send_code(ce) == read
