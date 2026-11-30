"""Test suite of the channel contract (AR-01), run against every channel provider.

A harness creates a group room with a person, a second person, a guest and
the assistant, and lets people write. The suite then checks what the
provider delivers to the core.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.channels.contract import REQUIRED, ChannelEvent, ChannelProvider
from app.channels.outbound import MARK


class Harness(Protocol):
    @property
    def provider(self) -> ChannelProvider: ...

    own_id: str
    person: str
    other: str
    guest: str

    def new_room(self) -> str: ...
    def say(
        self,
        who: str,
        room: str,
        text: str,
        *,
        mention_assistant: bool = False,
        reply_to: str | None = None,
    ) -> str: ...
    def rename(self, who: str, room: str, display_name: str) -> None: ...
    def join(self, who: str, room: str) -> None: ...
    def leave(self, who: str, room: str) -> None: ...
    def mark_of(self, room: str, message_id: str) -> dict[str, str]: ...
    def count_with_text(self, room: str, text: str) -> int: ...


@dataclass
class Result:
    name: str
    ok: bool
    note: str = ""


def run(h: Harness) -> list[Result]:
    p = h.provider
    room = h.new_room()
    h.say(h.person, room, "Bitte Status", mention_assistant=True)
    h.say(h.other, room, "ohne Ansprache")
    h.join(h.guest, room)
    h.rename(h.guest, room, "anna")
    h.say(h.guest, room, "Ich bin anna")
    members_with_guest = p.members(room)
    h.leave(h.guest, room)
    events = p.events(room, None)
    msgs = [e for e in events if e.kind == "message"]

    def by(sender: str) -> list[ChannelEvent]:
        return [e for e in msgs if e.sender_id == sender]

    out = [
        Result("required_fields", all(all(getattr(e, f) for f in REQUIRED) for e in events)),
        Result("mention_reported", any(h.own_id in e.mentions for e in by(h.person))),
        Result("no_mention_without_address", all(h.own_id not in e.mentions for e in by(h.other))),
        Result(
            "join_and_leave",
            {("join", h.guest), ("leave", h.guest)} <= {(e.kind, e.sender_id) for e in events},
        ),
        Result(
            "member_list",
            {h.person, h.other, h.own_id, h.guest} <= members_with_guest
            and h.guest not in p.members(room),
        ),
        Result(
            "sender_id_not_display_name",
            all(e.sender_id != h.person for e in by(h.guest)) and bool(by(h.guest)),
        ),
    ]
    key = "suite:case-1:step-1"
    first = p.send(room, "Antwort der Assistenz", key, dict(MARK))
    p.send(room, "Antwort der Assistenz", key, dict(MARK))
    out.append(Result("send_idempotent", h.count_with_text(room, "Antwort der Assistenz") == 1))
    if getattr(p, "marks_supported", True):
        out.append(Result("machine_readable_mark", h.mark_of(room, first) == MARK))
    else:
        out.append(Result("machine_readable_mark", True, "channel has no metadata field"))
    reply = h.say(h.person, room, "Danke", reply_to=first)
    out.append(
        Result(
            "reply_to_own",
            any(e.message_id == reply and e.reply_to_own for e in p.events(room, None)),
        )
    )
    return out
