"""The rights intersection of everyone present in a group room (d&a F-R01, sicherheit 2.4).

The asker's own search finds the hits. For every further member one collective
`check_access` with that member's own delegation tells which of them the member
may see (procedure 2); the room gets the intersection. A member without
consent, without delegation or without a known person leaves the source with
public hits only (procedure 3), and so does a room of more than 25 members or
one that counts members it does not name. A source whose catalog entry
declares no procedure contributes nothing. Nothing is kept between questions
(F-R02): a right lost a moment ago counts at once.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

from app.core.platform_tools import is_person

MEMBERS_MAX = 25  # with the asker (ASS-22-A11, F-R03)
MAX_IDS = 100  # resources per collective call (contract V-05)

Resource = tuple[str, str]  # (type, id)
# One collective call for one member; None: the member cannot be checked.
MemberCheck = Callable[[str, tuple[Resource, ...]], Awaitable[frozenset[Resource] | None]]
# Whether the room may make this many checks now (ASS-22-A11); it takes all or none.
Budget = Callable[[int], Awaitable[bool]]


@dataclass(frozen=True)
class Hit:
    type: str
    id: str
    public: bool = False

    @property
    def resource(self) -> Resource:
        return (self.type, self.id)


@dataclass(frozen=True)
class Intersection:
    kept: tuple[Hit, ...]
    # Something the asker found is not in the room's answer (ASS-24, for the asker only).
    withheld: bool
    # How the source was computed: "check_access", "public_only" or "none".
    procedure: str
    # `check_access` calls made, one per member checked.
    checked: int = 0
    # The limit per room and minute applied: public hits only, nobody checked.
    limited: bool = False


async def intersect(
    hits: Iterable[Hit],
    others: Iterable[str],
    check: MemberCheck | None,
    declared: bool,  # noqa: FBT001 - the catalog's word on the source
    *,
    count: int | None = None,
    budget: Budget | None = None,
) -> Intersection:
    """The hits every member may see; `others` are the members besides the asker.

    `count` is the number of members the room states, with the asker. A room
    that counts more members than it names has members nobody can check:
    public hits only (procedure 3). `budget` is asked once for all checks of
    the read before the first; the gate always passes its limit per room.
    """
    found = tuple(dict.fromkeys(hits))
    if not declared:
        return Intersection((), bool(found), "none")
    members = tuple(dict.fromkeys(others))
    public = tuple(h for h in found if h.public)
    closed = tuple(h for h in found if not h.public)
    present = 1 + len(members)
    if (
        check is None
        or (count is not None and count != present)
        or present > MEMBERS_MAX
        or not all(is_person(m) for m in members)
    ):
        return Intersection(public, len(public) < len(found), "public_only")
    asked = tuple(dict.fromkeys(h.resource for h in closed))[:MAX_IDS]
    if asked and members and budget is not None and not await budget(len(members)):
        # Over the limit of the room (ASS-22-A11): nobody's delegation is used.
        return Intersection(public, len(public) < len(found), "public_only", limited=True)
    allowed = frozenset(asked)
    checked = 0
    for member in members:
        if not allowed:
            break
        answer = await check(member, asked)
        checked += 1
        if answer is None:
            # No consent or no delegation: only public content from this source.
            return Intersection(public, len(public) < len(found), "public_only", checked)
        allowed &= answer
    kept = public + tuple(h for h in closed if h.resource in allowed)
    return Intersection(kept, len(kept) < len(found), "check_access", checked)
