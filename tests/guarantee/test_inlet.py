"""Own inlet for conversation events with the checks of the Flow inlet (AR-02, ADR 0005, SE-56)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest

from app.services.inlet import Inlet, InletError

SECRET = "whsec_" + base64.b64encode(b"k" * 32).decode()
NOW = 1_800_000_000


def sign(body: bytes, wid: str = "msg_1", ts: int = NOW, secret: str = SECRET) -> dict[str, str]:
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()
    return {
        "webhook-id": wid,
        "webhook-timestamp": str(ts),
        "webhook-signature": "v1," + base64.b64encode(mac).decode(),
    }


def event(eid: str = "e1", source: str = "zulip://dev") -> bytes:
    return json.dumps(
        {
            "specversion": "1.0",
            "id": eid,
            "source": source,
            "type": "papaia.conversation.message.v1",
            "data": {"room": "r1", "sender": "u-17", "text": "Hallo"},
        }
    ).encode()


def inlet() -> Inlet:
    return Inlet({"zulip://dev": SECRET}, clock=lambda: NOW)


@pytest.mark.req("AR-02", "SE-56")
def test_signed_event_is_accepted_once() -> None:
    i = inlet()
    body = event()
    ev = i.receive(body, sign(body))
    assert ev is not None and ev["data"]["text"] == "Hallo"
    assert i.receive(body, sign(body, wid="msg_2")) is None  # same (source, id): duplicate


@pytest.mark.req("AR-02", "SE-56")
@pytest.mark.parametrize(
    ("headers_fn", "code"),
    [
        (lambda b: {}, "ASSIST-INLET-SIGNATURE"),
        (
            lambda b: sign(b, secret="whsec_" + base64.b64encode(b"x" * 32).decode()),
            "ASSIST-INLET-SIGNATURE",
        ),
        (lambda b: sign(b + b" "), "ASSIST-INLET-SIGNATURE"),
        (lambda b: sign(b, ts=NOW - 301), "ASSIST-INLET-WINDOW"),
        (lambda b: sign(b, ts=NOW + 301), "ASSIST-INLET-WINDOW"),
    ],
)
def test_unsigned_or_stale_events_are_refused(headers_fn: object, code: str) -> None:
    body = event()
    with pytest.raises(InletError) as err:
        inlet().receive(body, headers_fn(body))  # type: ignore[operator]
    assert err.value.code == code


@pytest.mark.req("AR-02")
def test_webhook_id_is_used_at_most_once() -> None:
    i = inlet()
    i.receive(event("e1"), sign(event("e1"), wid="w"))
    with pytest.raises(InletError) as err:
        i.receive(event("e2"), sign(event("e2"), wid="w"))
    assert err.value.code == "ASSIST-INLET-REPLAY"


@pytest.mark.req("AR-02")
def test_unknown_source_and_bad_envelope_are_refused() -> None:
    body = event(source="zulip://other")
    with pytest.raises(InletError) as err:
        inlet().receive(body, sign(body))
    assert err.value.code == "ASSIST-INLET-SIGNATURE"
    bad = json.dumps({"specversion": "0.3", "id": "x", "source": "zulip://dev"}).encode()
    with pytest.raises(InletError) as err:
        inlet().receive(bad, sign(bad))
    assert err.value.code == "ASSIST-INLET-ENVELOPE"
