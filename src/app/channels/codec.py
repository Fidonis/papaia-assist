"""Channel events and send requests as signed CloudEvents (AR-01, AR-02, AR-08).

The channel provider holds the account of the assistant in its channel; the
core holds no channel token. Both directions use CloudEvents 1.0 signed in the
Standard Webhooks way, checked on arrival by `Inlet`.

An event carries, besides the contract fields, the members of the room at the
time of the event (for the room profile, SE-10) and the direct room of the
sender with the assistant, if the provider knows one (ADR 0007), together with
the members of that direct room read at the same time: the core accepts it
as direct only if exactly the person and the assistant are in it.

The provider also names the person who wrote and her roles (`person`): the
web window takes both from the checked token of the session (ASS-01, L-A1).
One core serves every person of the installation; it takes the person only
from a signed event and never from its own environment.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app.channels.contract import ChannelEvent, ContractError, validate

if TYPE_CHECKING:
    from app.core.reminder_intents import ReminderAction
    from app.core.room_intents import RoomAction

EVENT_TYPE = "papaia.conversation.message.v1"
SEND_TYPE = "papaia.conversation.send.v1"
TYPING_OFF_TYPE = "papaia.conversation.typing-off.v1"


# The person of an event: printable without space or quote, like a person id
# of the platform; roles as the identity provider names them.
PERSON_ID = re.compile(r"[!#-~]{1,255}")
ROLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
ROLES_MAX = 64
_PERSON_KEYS = frozenset({"id", "roles"})


@dataclass(frozen=True)
class EventPerson:
    """The person who wrote, with her roles, as the signing provider names her."""

    id: str
    roles: frozenset[str]

    @classmethod
    def signed_in(cls, subject: str, roles: frozenset[str]) -> EventPerson:
        """The person of a checked session: roles of another form are left out.

        Leaving a role out only narrows what the turn may show (SE-10).
        """
        kept = sorted(r for r in roles if ROLE.fullmatch(r))[:ROLES_MAX]
        return cls(subject, frozenset(kept))


@dataclass(frozen=True)
class DirectRoom:
    room: str
    members: tuple[str, ...]  # joined and invited, read with the event


_FIELDS = ("instance", "room", "sender_id", "display_name", "kind", "message_id", "text")


def encode_event(
    e: ChannelEvent,
    *,
    source: str,
    members: tuple[str, ...],
    dm: DirectRoom | None,
    memory: tuple[str, ...] = (),
    person: EventPerson | None = None,
) -> dict[str, Any]:
    """The event; `memory` are the entries of a group room of the window (ADR 0058).

    `person` is the signed-in person who wrote and her roles (ASS-01).
    """
    data: dict[str, Any] = {f: getattr(e, f) for f in _FIELDS}
    data |= {
        "mentions": sorted(e.mentions),
        "reply_to_own": e.reply_to_own,
        "direct": e.direct,
        "members": list(members),
        "dm": {"room": dm.room, "members": list(dm.members)} if dm else None,
    }
    if memory:
        data["room_memory"] = list(memory)
    if person is not None:
        data["person"] = {"id": person.id, "roles": sorted(person.roles)}
    return {
        "specversion": "1.0",
        "id": f"{e.instance}:{e.message_id}",
        "source": source,
        "type": EVENT_TYPE,
        "data": data,
    }


# Entries of a room in one event at most, and their length (ADR 0058).
ROOM_MEMORY_MAX = 20
ROOM_MEMORY_TEXT = 2000
_ROOM = re.compile(r"^room:[0-9a-f]{32}$")


def event_memory(ce: dict[str, Any]) -> tuple[str, ...]:
    """The room memory an event carries: only for a group room of the window, else none.

    A direct conversation never takes an entry of a room (ASS-26-A2); a
    malformed list counts as none.
    """
    d = ce.get("data")
    if not isinstance(d, dict) or d.get("direct") or not _ROOM.fullmatch(str(d.get("room", ""))):
        return ()
    raw = d.get("room_memory")
    if not isinstance(raw, list) or len(raw) > ROOM_MEMORY_MAX:
        return ()
    if not all(isinstance(t, str) and 0 < len(t) <= ROOM_MEMORY_TEXT for t in raw):
        return ()
    return tuple(raw)


def event_person(ce: dict[str, Any]) -> EventPerson | None:
    """The person an event names, or None when it names none or a malformed one.

    Only the exact shape counts: an object with `id` and `roles`, nothing else;
    a person id and at most 64 distinct roles of the allowed form.
    """
    d = ce.get("data")
    raw = d.get("person") if isinstance(d, dict) else None
    if not isinstance(raw, dict) or set(raw) != _PERSON_KEYS:
        return None
    pid, roles = raw["id"], raw["roles"]
    if not isinstance(pid, str) or not PERSON_ID.fullmatch(pid):
        return None
    if not isinstance(roles, list) or len(roles) > ROLES_MAX:
        return None
    if not all(isinstance(r, str) and ROLE.fullmatch(r) for r in roles):
        return None
    if len(set(roles)) != len(roles):
        return None
    return EventPerson(pid, frozenset(roles))


def decode_event(
    ce: dict[str, Any],
) -> tuple[ChannelEvent, tuple[str, ...], DirectRoom | None]:
    d = ce.get("data")
    if ce.get("type") != EVENT_TYPE or not isinstance(d, dict):
        raise ContractError("not a conversation event")
    try:
        e = ChannelEvent(
            **{f: str(d.get(f) or "") for f in _FIELDS},
            mentions=frozenset(str(m) for m in d.get("mentions", [])),
            reply_to_own=bool(d.get("reply_to_own")),
            direct=bool(d.get("direct")),
        )
        members = tuple(str(m) for m in d.get("members", []))
        raw = d.get("dm")
        dm = (
            DirectRoom(str(raw["room"]), tuple(str(m) for m in raw["members"]))
            if isinstance(raw, dict) and raw.get("room")
            else None
        )
    except (TypeError, KeyError) as exc:
        raise ContractError("malformed conversation event") from exc
    return validate(e), members, dm


def encode_send(  # noqa: PLR0913 - a send request with its optional parts
    room: str,
    text: str,
    key: str,
    *,
    source: str,
    code: str = "",
    card: str = "",
    label: str = "",
    action: Mapping[str, Any] | None = None,
    params: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """A send request; `code` names the error a text stands for (ASS-46, ADR 0045).

    A channel that shows messages of pattern 8 (the web window) shows the
    code's message instead of the text; every other channel sends the text.
    A card of remembering (ADR 0049) also carries its content and label: the
    web window draws it with its buttons, every other channel sends the text.
    A wish for a group room of the window (ADR 0058) carries its action.
    `params` are the values of the code's placeholders, from the server's
    own values (ASS-46-A3); the window checks them against the code.
    """
    data: dict[str, Any] = {"room": room, "text": text, "key": key}
    if action is not None:
        data["action"] = dict(action)
    if code:
        data["code"] = code
        if params:
            data["params"] = dict(params)
    if card:
        data["card"] = {"content": card, "label": label}
    return {
        "specversion": "1.0",
        "id": key,
        "source": source,
        "type": SEND_TYPE,
        "data": data,
    }


def decode_send(ce: dict[str, Any]) -> tuple[str, str, str]:
    d = ce.get("data")
    if ce.get("type") != SEND_TYPE or not isinstance(d, dict):
        raise ContractError("not a send request")
    room, text, key = (str(d.get(k) or "") for k in ("room", "text", "key"))
    if not (room and text and key):
        raise ContractError("send request without room, text or key")
    return room, text, key


def encode_typing_off(room: str, key: str, *, source: str) -> dict[str, Any]:
    """The core ends the typing indicator when no answer goes to the room (NF-01)."""
    return {
        "specversion": "1.0",
        "id": key,
        "source": source,
        "type": TYPING_OFF_TYPE,
        "data": {"room": room},
    }


_CODE = re.compile(r"^ASSIST-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
MAX_CODE = 64


def send_code(ce: dict[str, Any]) -> str:
    """The error code of a send request, or "" when it carries none or a malformed one."""
    d = ce.get("data")
    code = d.get("code") if isinstance(d, dict) else None
    return code if isinstance(code, str) and len(code) <= MAX_CODE and _CODE.fullmatch(code) else ""


MAX_PARAMS = 3
MAX_PARAM = 80
_PARAM_NAME = re.compile(r"[a-z]{1,20}")


def send_params(ce: dict[str, Any]) -> dict[str, str] | None:
    """The values of a send's code: names and short texts only; None when malformed.

    No values is an empty mapping. Which names a code takes is checked by the
    window against its catalogue (`app.states.check_values`).
    """
    d = ce.get("data")
    raw = d.get("params", {}) if isinstance(d, dict) else {}
    if not isinstance(raw, dict) or len(raw) > MAX_PARAMS:
        return None
    for name, value in raw.items():
        if not isinstance(name, str) or not _PARAM_NAME.fullmatch(name):
            return None
        if not isinstance(value, str) or len(value) > MAX_PARAM:
            return None
    return dict(raw)


def send_card(ce: dict[str, Any]) -> tuple[str, str, str] | None:
    """Code, label and content of a card, or None when it is none or malformed.

    A card of remembering (ADR 0049) names one of its labels; the card of a
    writing tool (ADR 0055) has the label `write`.
    """
    from app.core.memory_capture import CARD_CODES, CARD_LABELS, text_of  # noqa: PLC0415
    from app.core.write_card import CARD_LABEL, CARD_WRITE  # noqa: PLC0415

    d = ce.get("data")
    raw = d.get("card") if isinstance(d, dict) else None
    code = send_code(ce)
    labels = {**dict.fromkeys(CARD_CODES, CARD_LABELS), CARD_WRITE: (CARD_LABEL,)}
    if code not in labels or not isinstance(raw, dict) or set(raw) != {"content", "label"}:
        return None
    content = text_of({"text": raw["content"]})
    if content is None or content != raw["content"] or raw["label"] not in labels[code]:
        return None
    return code, str(raw["label"]), content


def decode_typing_off(ce: dict[str, Any]) -> str:
    d = ce.get("data")
    if ce.get("type") != TYPING_OFF_TYPE or not isinstance(d, dict) or not d.get("room"):
        raise ContractError("not a typing-off request")
    return str(d["room"])


def signed(ce: dict[str, Any], secret: str, *, now: int) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(ce, ensure_ascii=False, separators=(",", ":")).encode()
    wid = "msg_" + secrets.token_hex(12)
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{wid}.{now}.".encode() + body, hashlib.sha256).digest()
    return body, {
        "content-type": "application/json",
        "webhook-id": wid,
        "webhook-timestamp": str(now),
        "webhook-signature": "v1," + base64.b64encode(mac).decode(),
    }


def send_action(ce: dict[str, Any]) -> RoomAction | ReminderAction | None:
    """The wish a send carries, or None; ContractError if malformed.

    A wish for a group room (ADR 0058) or about the reminders of the person
    of a direct window (ADR 0062); the kinds of the two never overlap.
    """
    from app.core import reminder_intents  # noqa: PLC0415
    from app.core.room_intents import parse_action  # noqa: PLC0415

    d = ce.get("data")
    if not isinstance(d, dict) or "action" not in d:
        return None
    try:
        if reminder_intents.is_reminder_action(d["action"]):
            return reminder_intents.parse_action(d["action"])
        return parse_action(d["action"])
    except ValueError as exc:
        raise ContractError("malformed action of a send request") from exc
