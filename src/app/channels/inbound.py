"""What reaches the core from a group room (FA-02, FA-08, FA-09, DS-07).

The provider drops unaddressed messages before the core; only a count
remains. In the attentive mode (off for the organisation until released),
messages of persons who switched it on for themselves are evaluated; the
message such a person replies to is read once as context and never stored.
A personal assistant appears in a room only when its own person calls it
there and the room allows assistants.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from app.channels.addressing import Addressing
from app.channels.contract import ChannelEvent, validate


@dataclass
class RoomSettings:
    room_enabled: bool = False  # attentive mode allowed in this room
    assistants_allowed: bool = False
    attentive_persons: set[str] = field(default_factory=set)

    def enable_attentive(self, person: str, *, org_enabled: bool) -> None:
        if not org_enabled:
            raise PermissionError("the organisation has not released the attentive mode")
        self.attentive_persons.add(person)

    def disable_attentive(self, person: str) -> None:
        self.attentive_persons.discard(person)

    def visible_notice(self) -> str:
        return "attentive:" + ",".join(sorted(self.attentive_persons))


@dataclass
class InboundFilter:
    addressing: Addressing
    # Assistants talk to each other only over their own endpoint (SE-30).
    assistant_accounts: frozenset[str] = frozenset()
    stored: list[ChannelEvent] = field(default_factory=list)
    dropped_count: int = 0

    def accept(
        self,
        e: ChannelEvent,
        room: RoomSettings,
        *,
        replied_to: ChannelEvent | None = None,
    ) -> ChannelEvent | None:
        validate(e)
        if e.kind != "message":
            return e  # joins and leaves update the room profile, no content
        if e.sender_id in self.assistant_accounts:
            self.dropped_count += 1
            return None
        addressed = self.addressing.addressed(e)
        attentive = room.room_enabled and e.sender_id in room.attentive_persons
        if not (addressed or attentive):
            self.dropped_count += 1
            return None
        self.stored.append(e)
        if replied_to is not None and attentive:
            return replace(e, context_transient=replied_to.text)
        return e

    def personal_call(self, e: ChannelEvent, *, principal: str, room: RoomSettings) -> bool:
        return room.assistants_allowed and e.sender_id == principal and self.addressing.addressed(e)
