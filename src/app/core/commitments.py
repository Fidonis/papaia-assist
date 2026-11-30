"""Commitments (FA-30, FA-31).

A commitment exists only when the committed person calls for it or confirms
a proposal. It is visible to that person and to the members of the room
where it arose; there is no view across persons.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Commitment:
    id: str
    person: str
    room: str
    text: str
    due: float


@dataclass
class Commitments:
    _proposed: dict[str, Commitment] = field(default_factory=dict)
    _active: dict[str, Commitment] = field(default_factory=dict)
    _reminded: set[str] = field(default_factory=set)

    def propose(self, *, person: str, room: str, text: str, due: float) -> str:
        cid = uuid.uuid4().hex
        self._proposed[cid] = Commitment(cid, person, room, text[:300], due)
        return cid

    def confirm(self, cid: str, *, by: str) -> None:
        c = self._proposed[cid]
        if c.person != by:
            raise PermissionError("only the committed person confirms")
        self._active[cid] = self._proposed.pop(cid)

    def of(self, person: str, *, viewer: str) -> list[Commitment]:
        if viewer != person:
            raise PermissionError("no view of another person's commitments")
        return [c for c in self._active.values() if c.person == person]

    def in_room(self, room: str, *, member: str, room_members: set[str]) -> list[Commitment]:
        if member not in room_members:
            raise PermissionError("only members of the room see its commitments")
        return [c for c in self._active.values() if c.room == room]

    def reminders(
        self, *, now: float, at_work: Callable[[str], bool], lead_s: float
    ) -> list[Commitment]:
        out = []
        for c in self._active.values():
            if c.id in self._reminded or not (c.due - lead_s <= now < c.due):
                continue
            if at_work(c.person):
                self._reminded.add(c.id)
                out.append(c)
        return out
