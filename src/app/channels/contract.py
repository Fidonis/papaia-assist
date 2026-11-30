"""Channel contract (AR-01): provider contract v1 of Flow with a conversation profile.

Events: message, edit, join, leave. Actions: send, react, member list.
Mandatory fields of every event: channel instance, room, sender id set by
the channel server (never a display name), kind, message id; addressing
facts (mentions, reply to the assistant) as the channel reports them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

EVENT_KINDS = ("message", "edit", "join", "leave")
REQUIRED = ("instance", "room", "sender_id", "kind", "message_id")


class ContractError(ValueError):
    code = "ASSIST-CHANNEL-CONTRACT"


@dataclass(frozen=True)
class ChannelEvent:
    instance: str
    room: str
    sender_id: str
    display_name: str
    kind: str
    message_id: str
    text: str = ""
    mentions: frozenset[str] = field(default_factory=frozenset)
    reply_to_own: bool = False
    direct: bool = False
    context_transient: str | None = None  # replied-to text, read and never stored


def validate(e: ChannelEvent) -> ChannelEvent:
    for name in REQUIRED:
        if not getattr(e, name):
            raise ContractError(f"missing field {name}")
    if e.kind not in EVENT_KINDS:
        raise ContractError(f"unknown kind {e.kind}")
    return e


class ChannelProvider(Protocol):
    """What every channel provider offers the core."""

    instance: str

    def events(self, room: str, since: str | None) -> list[ChannelEvent]: ...

    def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str: ...

    def react(self, room: str, message_id: str, reaction: str) -> None: ...

    def members(self, room: str) -> set[str]: ...
