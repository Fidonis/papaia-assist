"""Room profile and audience rule as pure functions (SE-10 to SE-15, ADR 0007).

The effective roles of a room are the intersection of the roles of all
members, bounded by the assistant's mandate. An unlinked member makes the room
external. A member list older than five minutes allows nothing. The rights of
whoever asks never widen the profile: the function has no notion of an asker.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import reduce

from app.core.content import DataClass

MEMBER_LIST_MAX_AGE_S = 300
THIRD_PARTY_CEILING = DataClass.INTERNAL

DENIALS = (
    "member_list_stale",
    "room_external",
    "roles_missing",
    "handling_mark",
    "data_class",
    "not_in_mandate",
)

# The `data_class` denial when only the model's ceiling keeps the content out
# (ASS-36-A1): the room could see it, the model may not.
MODEL_CLASS = "model_class"

NEUTRAL_REPLY = "assist.room.cannot_answer_here"


@dataclass(frozen=True)
class Member:
    id: str
    roles: frozenset[str]
    linked: bool


@dataclass(frozen=True)
class Room:
    id: str
    members: tuple[Member, ...]
    data_class: DataClass
    members_age_s: int
    third_party_channel: bool


@dataclass(frozen=True)
class Source:
    id: str
    roles: frozenset[str]
    marks: frozenset[str]
    data_class: DataClass | None


@dataclass(frozen=True)
class Unlock:
    """SE-15: the owner of a source unlocks it for one room and member list."""

    source: str
    room: str
    members: frozenset[str]
    by: str


@dataclass(frozen=True)
class Profile:
    room: str
    member_ids: frozenset[str]
    roles: frozenset[str]
    external: bool
    stale: bool
    data_class_ceiling: DataClass
    mandate: frozenset[str]
    unlocks: frozenset[Unlock]
    # The room's own ceiling when the model's ceiling lowered it (`for_model`).
    room_ceiling: DataClass | None = None


@dataclass(frozen=True)
class AudienceDecision:
    allowed: bool
    reason: str


def room_profile(room: Room, mandate: frozenset[str], unlocks: Iterable[Unlock] = ()) -> Profile:
    external = any(not m.linked for m in room.members) or not room.members
    if external:
        roles: frozenset[str] = frozenset()
    else:
        roles = reduce(lambda a, b: a & b, (m.roles for m in room.members)) & mandate
    ceiling = room.data_class
    if room.third_party_channel:
        ceiling = min(ceiling, THIRD_PARTY_CEILING)
    member_ids = frozenset(m.id for m in room.members)
    valid = frozenset(u for u in unlocks if u.room == room.id and u.members == member_ids)
    return Profile(
        room=room.id,
        member_ids=member_ids,
        roles=roles,
        external=external,
        stale=room.members_age_s > MEMBER_LIST_MAX_AGE_S,
        data_class_ceiling=ceiling,
        mandate=mandate,
        unlocks=valid,
    )


def for_model(p: Profile, ceiling: DataClass) -> Profile:
    """The profile with the model's class ceiling: content above it never reaches a model."""
    if ceiling >= p.data_class_ceiling:
        return p
    room = p.data_class_ceiling if p.room_ceiling is None else p.room_ceiling
    return replace(p, data_class_ceiling=ceiling, room_ceiling=room)


def held_for_model(p: Profile, cls: DataClass) -> bool:
    """Above the ceiling only because of the model, not because of the room."""
    return p.room_ceiling is not None and p.data_class_ceiling < cls <= p.room_ceiling


def source_allowed(p: Profile, s: Source) -> AudienceDecision:
    if p.stale:
        return AudienceDecision(False, "member_list_stale")
    if p.external and (s.roles or s.data_class is not DataClass.PUBLIC):
        return AudienceDecision(False, "room_external")
    unlocked = any(u.source == s.id for u in p.unlocks)
    if not unlocked and not s.roles <= p.roles:
        return AudienceDecision(False, "roles_missing")
    if s.marks:
        return AudienceDecision(False, "handling_mark")
    cls = s.data_class if s.data_class is not None else DataClass.highest()
    if cls > p.data_class_ceiling:
        return AudienceDecision(False, MODEL_CLASS if held_for_model(p, cls) else "data_class")
    if not s.roles <= p.mandate:
        return AudienceDecision(False, "not_in_mandate")
    return AudienceDecision(True, "allowed")


def answer_route(
    p: Profile,
    sources: Iterable[Source],
    *,
    recipients_bound: bool,
    direct: bool = False,
) -> str:
    """ADR 0007: where an answer built from allowed sources may go.

    Checking the member list and sending are not atomic on any channel (S5).
    In a group room whose members can change during an answer, only content
    that any newcomer may see goes into the room: sources without required
    roles and of class public. Everything else goes as a direct message to the
    asking person; the room receives the neutral reply. A channel that binds
    the recipients at send time (measured per ADR) and a direct room keep the
    answer in the room.
    """
    if direct or recipients_bound:
        return "room"
    for s in sources:
        if s.roles or s.marks or s.data_class is not DataClass.PUBLIC:
            return "direct"
    return "room"


def neutral_reply(*, has_personal_assistant: bool, content_exists: bool) -> str:
    """SE-12: the same message in the room whether or not content exists."""
    del content_exists  # deliberately unused: the room must not learn it
    suffix = "dm" if has_personal_assistant else "signed_in_chat"
    return f"{NEUTRAL_REPLY}.{suffix}"
