"""Inbound webhooks of Talk, Zulip, Teams and Rocket.Chat (AR-01, FA-02)."""

from __future__ import annotations

import json
import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.channels.webhooks import (
    WebhookError,
    rocketchat_event,
    rocketchat_message_id,
    talk_event,
    talk_signature,
    talk_verify,
    teams_events,
    teams_verify,
    zulip_outgoing,
)

SECRET = "x" * 64
RANDOM = "r" * 64


@pytest.mark.req("AR-01")
def test_talk_signature_is_checked() -> None:
    body = b'{"type":"Create"}'
    talk_verify(SECRET, RANDOM, talk_signature(SECRET, RANDOM, body), body)
    with pytest.raises(WebhookError):
        talk_verify(SECRET, RANDOM, talk_signature(SECRET, RANDOM, body), body + b" ")
    with pytest.raises(WebhookError):
        talk_verify(SECRET, "short", talk_signature(SECRET, "short", body), body)


@pytest.mark.req("AR-01")
def test_talk_activity_becomes_a_contract_event() -> None:
    payload = {
        "type": "Create",
        "actor": {"type": "Person", "id": "users/anna", "name": "Anna"},
        "object": {
            "type": "Note",
            "id": "41",
            "name": "message",
            "content": json.dumps(
                {
                    "message": "{mention-user1} Status?",
                    "parameters": {
                        "mention-user1": {"type": "user", "id": "assist", "name": "Vera"}
                    },
                }
            ),
        },
        "target": {"type": "Collection", "id": "tok123", "name": "Vertrieb"},
    }
    e = talk_event(payload, instance="talk-1")
    assert e is not None
    assert (e.room, e.sender_id, e.message_id) == ("tok123", "users/anna", "41")
    assert e.mentions == frozenset({"users/assist"})


@pytest.mark.req("FA-02", "AR-01")
def test_zulip_outgoing_webhook_carries_only_mentions_and_direct_messages() -> None:
    message: dict[str, Any] = {
        "id": 7,
        "sender_id": 11,
        "sender_full_name": "Anna",
        "content": "@**Vera** Status",
        "stream_id": 3,
        "subject": "Angebote",
        "type": "stream",
    }
    base: dict[str, Any] = {
        "token": "t0k",
        "trigger": "mention",
        "message": message,
    }
    e = zulip_outgoing(base, token="t0k", instance="z", own_id="99")
    assert e.room == "3/Angebote" and e.mentions == frozenset({"99"})
    dm = {**base, "trigger": "direct_message", "message": {**message, "type": "private"}}
    assert zulip_outgoing(dm, token="t0k", instance="z", own_id="99").direct
    with pytest.raises(WebhookError):
        zulip_outgoing({**base, "token": "wrong"}, token="t0k", instance="z", own_id="99")


def _keys() -> tuple[Any, Any]:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return priv, priv.public_key()


class _Keys:
    def __init__(self, pub: Any) -> None:
        self.pub = pub

    def get_signing_key_from_jwt(self, token: str) -> Any:
        return type("K", (), {"key": self.pub})()


@pytest.mark.req("AR-01")
def test_teams_requests_need_a_valid_bot_service_token() -> None:
    priv, pub = _keys()
    claims = {
        "iss": "https://api.botframework.example",
        "aud": "app-1",
        "exp": int(time.time()) + 60,
    }
    good = jwt.encode(claims, priv, algorithm="RS256")
    kw = {"keys": _Keys(pub), "app_id": "app-1", "issuer": "https://api.botframework.example"}
    assert teams_verify(good, **kw)["aud"] == "app-1"  # type: ignore[arg-type]
    for bad in (
        {**claims, "aud": "other"},
        {**claims, "exp": int(time.time()) - 5},
        {**claims, "iss": "https://evil.example"},
    ):
        with pytest.raises(WebhookError):
            teams_verify(jwt.encode(bad, priv, algorithm="RS256"), **kw)  # type: ignore[arg-type]
    other, _ = _keys()
    with pytest.raises(WebhookError):
        teams_verify(jwt.encode(claims, other, algorithm="RS256"), **kw)  # type: ignore[arg-type]


@pytest.mark.req("AR-01")
def test_teams_activities_use_the_entra_object_id_and_report_mentions() -> None:
    msg = {
        "type": "message",
        "id": "1700",
        "text": "<at>Vera</at> Status?",
        "from": {"id": "29:abc", "aadObjectId": "oid-anna", "name": "Anna"},
        "conversation": {"id": "19:room", "conversationType": "channel"},
        "entities": [{"type": "mention", "mentioned": {"id": "28:bot", "name": "Vera"}}],
    }
    [e] = teams_events(msg, instance="teams-1", own_id="28:bot")
    assert (e.sender_id, e.text, e.mentions) == ("oid-anna", "Status?", frozenset({"28:bot"}))
    upd = {
        "type": "conversationUpdate",
        "id": "u1",
        "conversation": {"id": "19:room"},
        "membersAdded": [{"id": "29:g", "aadObjectId": "oid-guest"}],
    }
    assert [(x.kind, x.sender_id) for x in teams_events(upd, instance="t", own_id="28:bot")] == [
        ("join", "oid-guest")
    ]


@pytest.mark.req("AR-01")
def test_rocketchat_messages_and_membership() -> None:
    m = {
        "_id": "m1",
        "rid": "GENERAL",
        "msg": "@vera Status?",
        "u": {"_id": "u-anna", "username": "anna", "name": "Anna"},
        "mentions": [{"_id": "u-bot", "username": "vera"}],
    }
    e = rocketchat_event(m, instance="rc", own_id="u-bot")
    assert e is not None and e.mentions == frozenset({"u-bot"})
    j = rocketchat_event(
        {"_id": "m2", "rid": "GENERAL", "t": "uj", "u": {"_id": "u-g", "username": "g"}},
        instance="rc",
        own_id="u-bot",
    )
    assert j is not None and j.kind == "join"
    assert rocketchat_message_id("case:1") == rocketchat_message_id("case:1")
    assert len(rocketchat_message_id("case:1")) == 17  # noqa: PLR2004
