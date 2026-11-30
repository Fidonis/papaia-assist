"""Inbound paths of channels that push events (Heft section 15).

* Nextcloud Talk webhook bot: body signed with HMAC-SHA256 over random and
  body; replies signed over random and message. Events in Activity Streams.
* Zulip outgoing webhook bot: receives only direct messages and mentions
  (FA-02 at the source); a shared token authenticates the call.
* Microsoft Teams through the bot service: a signed JWT per request
  (issuer, audience = bot app id), activities of type message and
  conversationUpdate. The stable sender id is the Entra object id.
* Rocket.Chat: message objects of the REST and realtime API; the client may
  set the message id, which serves as idempotency key.

Talk, Zulip, Teams and Rocket.Chat shapes follow the public documentation of
each operator; Teams and Rocket.Chat are checked against stand-ins only.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from typing import Any

import jwt

from app.channels.contract import ChannelEvent, validate


class WebhookError(PermissionError):
    code = "ASSIST-CHANNEL-SIGNATURE"


# --- Nextcloud Talk -----------------------------------------------------------


def talk_signature(secret: str, random: str, payload: bytes) -> str:
    return hmac.new(secret.encode(), random.encode() + payload, hashlib.sha256).hexdigest()


def talk_verify(secret: str, random: str, signature: str, body: bytes) -> None:
    if len(random) < 32 or not hmac.compare_digest(  # noqa: PLR2004
        talk_signature(secret, random, body), signature.lower()
    ):
        raise WebhookError("invalid Talk bot signature")


def talk_event(payload: dict[str, Any], *, instance: str) -> ChannelEvent | None:
    kind = payload.get("type")
    room = str(payload.get("target", {}).get("id", ""))
    actor = payload.get("actor", {})
    if kind in ("Join", "Leave"):
        return validate(
            ChannelEvent(
                instance,
                room,
                str(actor.get("id", "")),
                str(actor.get("name", "")),
                kind.lower(),
                f"{kind}-{actor.get('id')}",
            )
        )
    if kind != "Create" or actor.get("type") != "Person":
        return None
    obj = payload.get("object", {})
    content = json.loads(obj.get("content") or "{}")
    params = content.get("parameters") or {}
    mentions = frozenset(
        f"users/{p['id']}"
        for p in params.values()
        if isinstance(p, dict) and p.get("type") == "user"
    )
    return validate(
        ChannelEvent(
            instance,
            room,
            str(actor["id"]),
            str(actor.get("name", "")),
            "message",
            str(obj.get("id", "")),
            text=str(content.get("message", "")),
            mentions=mentions,
        )
    )


# --- Zulip outgoing webhook ---------------------------------------------------


def zulip_outgoing(
    payload: dict[str, Any], *, token: str, instance: str, own_id: str
) -> ChannelEvent:
    if not hmac.compare_digest(str(payload.get("token", "")), token):
        raise WebhookError("invalid Zulip webhook token")
    m = payload["message"]
    direct = m.get("type") == "private"
    room = f"dm:{m['sender_id']}" if direct else f"{m['stream_id']}/{m['subject']}"
    mentioned = payload.get("trigger") == "mention"
    return validate(
        ChannelEvent(
            instance,
            room,
            str(m["sender_id"]),
            str(m.get("sender_full_name", "")),
            "message",
            str(m["id"]),
            text=str(m.get("content", "")),
            mentions=frozenset({own_id}) if mentioned else frozenset(),
            direct=direct,
        )
    )


# --- Microsoft Teams ----------------------------------------------------------

_AT = re.compile(r"<at>[^<]*</at>\s*")


def teams_verify(token: str, *, keys: jwt.PyJWKClient, app_id: str, issuer: str) -> dict[str, Any]:
    try:
        key = keys.get_signing_key_from_jwt(token)
        claims: dict[str, Any] = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=app_id,
            issuer=issuer,
            options={"require": ["exp", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise WebhookError("invalid bot service token") from exc
    return claims


def teams_events(activity: dict[str, Any], *, instance: str, own_id: str) -> list[ChannelEvent]:
    conv = activity.get("conversation", {})
    room = str(conv.get("id", ""))
    if activity.get("type") == "conversationUpdate":
        out = []
        for kind, key in (("join", "membersAdded"), ("leave", "membersRemoved")):
            for m in activity.get(key) or []:
                uid = str(m.get("aadObjectId") or m.get("id"))
                out.append(
                    validate(
                        ChannelEvent(
                            instance,
                            room,
                            uid,
                            str(m.get("name", "")),
                            kind,
                            f"{activity.get('id')}-{kind}-{uid}",
                        )
                    )
                )
        return out
    if activity.get("type") != "message":
        return []
    frm = activity.get("from", {})
    mentions = frozenset(
        str(e["mentioned"]["id"])
        for e in activity.get("entities") or []
        if e.get("type") == "mention" and "mentioned" in e
    )
    return [
        validate(
            ChannelEvent(
                instance,
                room,
                str(frm.get("aadObjectId") or frm.get("id")),
                str(frm.get("name", "")),
                "message",
                str(activity.get("id", "")),
                text=_AT.sub("", activity.get("text", "")),
                mentions=frozenset({own_id}) & mentions or mentions,
                direct=conv.get("conversationType") == "personal",
            )
        )
    ]


# --- Rocket.Chat ---------------------------------------------------------------


def rocketchat_event(msg: dict[str, Any], *, instance: str, own_id: str) -> ChannelEvent | None:
    t = msg.get("t")
    user = msg.get("u", {})
    if t in ("uj", "au", "ul", "ru"):
        kind = "join" if t in ("uj", "au") else "leave"
        return validate(
            ChannelEvent(
                instance,
                str(msg["rid"]),
                str(user.get("_id")),
                str(user.get("username", "")),
                kind,
                str(msg["_id"]),
            )
        )
    if t or user.get("_id") == own_id:
        return None
    return validate(
        ChannelEvent(
            instance,
            str(msg["rid"]),
            str(user["_id"]),
            str(user.get("name") or user.get("username", "")),
            "message",
            str(msg["_id"]),
            text=str(msg.get("msg", "")),
            mentions=frozenset(str(m["_id"]) for m in msg.get("mentions") or [] if "_id" in m),
        )
    )


def rocketchat_message_id(key: str) -> str:
    """Client-set message id from the idempotency key (Rocket.Chat accepts `_id`)."""
    return hashlib.sha256(key.encode()).hexdigest()[:17]
