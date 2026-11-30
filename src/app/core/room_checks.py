"""Rights checks of a group room: the limit per room and minute and the question's id.

ASS-22-A11 (ISB-B05 item 4): a question in a group room needs one collective
`check_access` per further member. The gate takes these calls from a tally
per room over a sliding minute that every worker of the module shares
(`assist.room_checks`, never a counter of one process). A question that
would go over the configured limit takes nothing: the room gets public
content only (procedure 3) and the fixed notice `ASSIST-ROOM-CHECK-LIMIT`;
no member's delegation is redeemed.

ASS-22-A13 (EXI-B17 A10, change Ä-10): assist-core makes one correlation id
per question and hands it to the gate with the room on every call. The gate
sends it on the asker's read and on every member's check, which also carries
`purpose: rights_check`; assist-core writes one `papaia.audit/1` row per room
question with the same id and counts only.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from papaia_kit.correlation import accept_correlation_id, new_correlation_id

if TYPE_CHECKING:
    from app.auth.audit import AuditLog

ENV = "ASSIST_ROOM_CHECKS_PER_MINUTE"
PER_MINUTE_MIN, PER_MINUTE_MAX = 1, 10_000
WINDOW_S = 60.0
LIMIT_CODE = "ASSIST-ROOM-CHECK-LIMIT"
PURPOSE = "rights_check"
OPERATION = "room_rights_check"
# A room as the tally and the audit row name it: channel instance and room id,
# or a digest of both where the id has other characters (a Matrix room id).
ROOM_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_QUESTION = frozenset({"id", "room"})


def per_minute_from_env(env: Mapping[str, str]) -> int:
    """The limit of the installation; without a whole number in range the gate does not start."""
    raw = (env.get("ASSIST_ROOM_CHECKS_PER_MINUTE") or "").strip()
    if raw.isascii() and raw.isdigit() and PER_MINUTE_MIN <= int(raw) <= PER_MINUTE_MAX:
        return int(raw)
    raise SystemExit(
        f"{ENV}: Bitte eine ganze Zahl von {PER_MINUTE_MIN} bis {PER_MINUTE_MAX} angeben"
        " (Rechteprüfungen je Raum und Minute)."
    )


def room_key(instance: str, room: str) -> str:
    """The key of a room for the tally and the audit row; never the raw id of another form."""
    raw = f"{instance}:{room}"
    if ROOM_KEY.fullmatch(raw):
        return raw
    digest = hashlib.sha256(raw.encode()).hexdigest()[:32]
    prefix = instance if ROOM_KEY.fullmatch(instance) and len(instance) <= 64 else "room"  # noqa: PLR2004
    return f"{prefix}:sha256-{digest}"


@dataclass(frozen=True)
class Question:
    """The question a call of the gate belongs to: its correlation id and its room."""

    correlation_id: str
    room: str

    @classmethod
    def new(cls, room: str) -> Question:
        return cls(new_correlation_id(), room)

    def to_json(self) -> dict[str, str]:
        return {"id": self.correlation_id, "room": self.room}

    @classmethod
    def from_json(cls, data: object) -> Question:
        """The question of a request; an id of the wrong form is replaced, never kept."""
        if not isinstance(data, Mapping) or set(data) != _QUESTION:
            raise ValueError("question")
        room = data["room"]
        if not isinstance(room, str) or not ROOM_KEY.fullmatch(room):
            raise ValueError("question")
        return cls(accept_correlation_id(data["id"]), room)


class Tally(Protocol):
    async def used(self, room: str, since: float) -> int:
        """Calls of the room since the time; older rows of every room are dropped."""
        ...

    async def add(self, room: str, at: float, calls: int) -> None: ...


class TallyStore(Protocol):
    def locked(self, room: str) -> AbstractAsyncContextManager[Tally]:
        """The room's tally, held against every other worker until the block ends."""
        ...


class RoomCheckLimit:
    """At most `per_minute` rights checks per room over a sliding minute."""

    def __init__(
        self, store: TallyStore, per_minute: int, *, clock: Callable[[], float] = time.time
    ) -> None:
        if not PER_MINUTE_MIN <= per_minute <= PER_MINUTE_MAX:
            raise ValueError("per_minute")
        self.store, self.per_minute, self.clock = store, per_minute, clock

    async def take(self, room: str, calls: int) -> bool:
        """Whether the question may make `calls` checks now; it takes all of them or none."""
        if calls < 0:
            raise ValueError("calls")
        if calls == 0:
            return True
        if calls > self.per_minute:
            return False
        now = self.clock()
        async with self.store.locked(room) as tally:
            if await tally.used(room, now - WINDOW_S) + calls > self.per_minute:
                return False
            await tally.add(room, now, calls)
        return True


class RoomChecks:
    """What the gate reported of the room checks of one question, for its audit row."""

    def __init__(self) -> None:
        self.reads = 0
        self.members = 0
        self.calls = 0
        self.limited = False

    def add(self, out: Mapping[str, Any]) -> None:
        """The `checks` of one answer of the gate; anything else is not counted."""
        checks = out.get("checks")
        if not isinstance(checks, Mapping):
            return
        calls, limited = checks.get("calls"), checks.get("limited")
        if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
            return
        if not isinstance(limited, bool):
            return
        self.reads += 1
        # One collective call per member and read: the members of the question.
        self.members = max(self.members, calls)
        self.calls += calls
        self.limited |= limited

    def audit(self, audit: AuditLog, *, sub: str, question: Question) -> None:
        """One row per room question that ran the check; counts only (ASS-22-A13)."""
        if self.reads:
            audit.room_check(
                sub=sub,
                correlation_id=question.correlation_id,
                room=question.room,
                members=self.members,
                calls=self.calls,
                limited=self.limited,
            )
