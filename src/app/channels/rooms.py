"""Room profiles kept current from join and leave events (SE-10, NF-05).

A join or leave changes the member list at once, so the next answer already
uses the new profile; a list older than five minutes allows nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.channels.contract import ChannelEvent
from app.core.audience import Member, Profile, Room, Unlock, room_profile
from app.core.content import DataClass


@dataclass
class _RoomState:
    members: dict[str, Member]
    fetched_at: float
    data_class: DataClass
    third_party: bool


@dataclass
class RoomProfiles:
    mandate: frozenset[str]
    _rooms: dict[str, _RoomState] = field(default_factory=dict)
    unlocks: list[Unlock] = field(default_factory=list)

    def set_members(
        self,
        room: str,
        members: list[Member],
        *,
        now: float,
        data_class: DataClass,
        third_party: bool,
    ) -> None:
        self._rooms[room] = _RoomState({m.id: m for m in members}, now, data_class, third_party)

    def on_event(self, e: ChannelEvent, *, member: Member | None, now: float) -> None:
        st = self._rooms.get(e.room)
        if st is None:
            return
        if e.kind == "join" and member is not None:
            st.members[member.id] = member
        elif e.kind == "leave":
            st.members.pop(e.sender_id, None)
        st.fetched_at = now

    def profile(self, room: str, *, now: float) -> Profile:
        st = self._rooms[room]
        r = Room(
            room,
            tuple(st.members.values()),
            st.data_class,
            int(now - st.fetched_at),
            st.third_party,
        )
        return room_profile(r, self.mandate, self.unlocks)
