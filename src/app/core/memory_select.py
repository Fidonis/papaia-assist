"""The entries a step may use, only where their source would be visible (F-A04, ADR 0046).

A pure function: the visibility checks of the sources are fetched beforehand
(`check_access` of the source's tool server, through the gate) and handed in
as an argument; nothing here reads or writes.

| label         | used when                                                        |
|---------------|------------------------------------------------------------------|
| `persoenlich` | the step runs in the person's direct room                        |
| `quelle`      | direct room, and every source was found visible at most 60 s ago; |
|               | a group room only through `room_entries`, every member sees it   |
| `raum`        | the group room the entry belongs to                              |
| `oeffentlich` | always                                                           |

A reference to a call of a tool (`is_resource`) names nothing a server knows, so no
server is asked about it: an entry with one is never used and never blocked for
it (ADR 0046 point 6).

A `quelle` entry whose source cannot be checked (no tool server offers
`check_access` for it, the server is down) is not used, but not blocked
either: only a "not allowed" blocks it. `effective_entries` never gives a
`quelle` entry to a group room: assist-api checks every member of a room of
the window and sends the entries along with the room's question
(`room_entries`, ADR 0058).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass

from app.core.memory import (
    ACTIVE,
    PERSONAL,
    PUBLIC,
    ROOM,
    SOURCE,
    MemoryEntry,
    SourceRef,
    is_resource,
)

# A check result is used for at most this long (KE-12, ISB-P07).
CHECK_MAX_AGE_S = 60
# Entries in one model request at most (ASS-07-A5), and the bounds of the setting.
PER_STEP_DEFAULT = 20
PER_STEP_MAX = 100
# Resources in one `check_access` call at most (contract of the standard operation).
CHECK_BATCH = 100

SourceKey = tuple[str, str, str]


def key_of(ref: SourceRef) -> SourceKey:
    """A source as the check knows it: server, type and id, never the class."""
    return (ref.catalog_id, ref.resource_type, ref.resource_id)


@dataclass(frozen=True)
class Check:
    """What `check_access` answered for the person about one source, and when."""

    allowed: bool
    at: float


def _fresh(check: Check | None, now: float) -> bool:
    return check is not None and 0 <= now - check.at <= CHECK_MAX_AGE_S


def to_check(
    entries: Iterable[MemoryEntry], checks: Mapping[SourceKey, Check], *, now: float
) -> list[SourceRef]:
    """The sources of active `quelle` entries without a fresh check, each once."""
    out: dict[SourceKey, SourceRef] = {}
    for e in entries:
        if e.state != ACTIVE or e.label != SOURCE:
            continue
        for ref in e.source_refs:
            if is_resource(ref) and not _fresh(checks.get(key_of(ref)), now):
                out.setdefault(key_of(ref), ref)
    return list(out.values())


def revoked(
    entries: Iterable[tuple[int, MemoryEntry]], checks: Mapping[SourceKey, Check], *, now: float
) -> list[int]:
    """Active `quelle` entries of which a source was found not visible: they are blocked."""
    return [
        eid
        for eid, e in entries
        if e.state == ACTIVE
        and e.label == SOURCE
        and any(
            is_resource(r)
            and _fresh(c := checks.get(key_of(r)), now)
            and c is not None
            and not c.allowed
            for r in e.source_refs
        )
    ]


def _usable(
    e: MemoryEntry, *, room: str, room_is_group: bool, checks: Mapping[SourceKey, Check], now: float
) -> bool:
    if e.state != ACTIVE:
        return False
    if e.label == PUBLIC:
        return True
    if room_is_group:
        return e.label == ROOM and e.label_room == room
    if e.label == PERSONAL:
        return True
    if e.label == SOURCE:
        return all(
            is_resource(r)
            and _fresh(c := checks.get(key_of(r)), now)
            and c is not None
            and c.allowed
            for r in e.source_refs
        )
    return False


def effective_entries(
    entries: Iterable[tuple[int, MemoryEntry]],
    *,
    room: str,
    room_is_group: bool,
    checks: Mapping[SourceKey, Check],
    now: float,
    limit: int = PER_STEP_DEFAULT,
) -> list[tuple[int, MemoryEntry]]:
    """The entries the step in `room` uses: at most `limit`, newest first."""
    if not 1 <= limit <= PER_STEP_MAX:
        raise ValueError(f"entries per step are 1 to {PER_STEP_MAX}")
    usable = [
        (eid, e)
        for eid, e in entries
        if _usable(e, room=room, room_is_group=room_is_group, checks=checks, now=now)
    ]
    usable.sort(key=lambda p: (p[1].created_at, p[0]), reverse=True)
    return usable[:limit]


async def room_entries(
    entries: Iterable[tuple[int, MemoryEntry]],
    members: Iterable[str],
    sees: Callable[[str, SourceRef], Awaitable[bool]],
    *,
    limit: int = PER_STEP_DEFAULT,
) -> list[tuple[int, MemoryEntry]]:
    """A person's entries a group room's step may use: `quelle` ones only, newest first.

    An entry goes only when every member present may see every one of its
    sources now (d&a 2.4, ASS-07-A2/A3); `sees` is the check of one member and
    one source, and a check that fails counts as not visible. A personal entry
    never goes into a group room.
    """
    if not 1 <= limit <= PER_STEP_MAX:
        raise ValueError(f"entries per step are 1 to {PER_STEP_MAX}")
    present = sorted(set(members))
    candidates = sorted(
        (
            (eid, e)
            for eid, e in entries
            if e.state == ACTIVE and e.label == SOURCE and all(map(is_resource, e.source_refs))
        ),
        key=lambda p: (p[1].created_at, p[0]),
        reverse=True,
    )
    out: list[tuple[int, MemoryEntry]] = []
    for eid, e in candidates:
        if len(out) >= limit:
            break
        if present and await _all_see(present, e.source_refs, sees):
            out.append((eid, e))
    return out


async def _all_see(
    members: list[str],
    refs: tuple[SourceRef, ...],
    sees: Callable[[str, SourceRef], Awaitable[bool]],
) -> bool:
    for member in members:
        for ref in refs:
            try:
                if not await sees(member, ref):
                    return False
            except Exception:  # noqa: BLE001 - a check that fails never opens a source
                return False
    return True
