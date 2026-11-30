"""Attention of a person: quiet hours, interruption budget, proactive levels.

FA-62: per person and event kind five levels, default 1, capped by the
organisation; only the person changes them (DS-11). FA-07 / FA-65: outside
working hours and beyond the daily budget (default three) nothing interrupts;
the event goes into the digest instead, also in proactive mode, and acting
(level 4) waits as well. FA-63: the question goes to the preferred channel and
carries content only up to that channel's data class. FA-64: without an
answer nothing happens; the question moves into the digest.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.core.content import DataClass

EVENT_KINDS = (
    "proposal_sent",
    "appointment_agreed",
    "commitment_given",
    "commitment_received",
    "deadline",
)
BEHAVIOUR = ("ignore", "digest", "ask", "prepare_and_ask", "act_and_report")
DEFAULT_LEVEL = 1
DEFAULT_BUDGET = 3
UNDO_WINDOW_S = 24 * 3600.0


@dataclass
class PersonAttention:
    person: str
    zone: ZoneInfo
    work: tuple[tuple[int, int], tuple[int, int]]
    channel: str
    channel_ceiling: DataClass
    # Level 3 only prepares drafts, which the installed default allows in the
    # own area (SE-21: level 2); acting (level 4) needs the organisation.
    org_ceiling: int = 3
    budget: int = DEFAULT_BUDGET
    workdays: tuple[int, ...] = (0, 1, 2, 3, 4)
    _levels: dict[str, int] = field(default_factory=dict)
    muted_kinds: set[str] = field(default_factory=set)
    muted_senders: set[str] = field(default_factory=set)

    def level(self, kind: str) -> int:
        return min(self._levels.get(kind, DEFAULT_LEVEL), self.org_ceiling)

    def set_level(self, kind: str, level: int, *, by: str) -> None:
        if by != self.person:
            raise PermissionError("only the person sets the proactive level")
        if kind not in EVENT_KINDS or not 0 <= level <= 4:  # noqa: PLR2004
            raise ValueError("unknown kind or level")
        self._levels[kind] = level

    def mute(self, *, kind: str | None = None, sender: str | None = None) -> None:
        if kind:
            self.muted_kinds.add(kind)
        if sender:
            self.muted_senders.add(sender.lower())

    def at_work(self, now: float) -> bool:
        local = datetime.fromtimestamp(now, UTC).astimezone(self.zone)
        start, end = self.work
        return local.weekday() in self.workdays and start <= (local.hour, local.minute) < end

    def local_day(self, now: float) -> str:
        return datetime.fromtimestamp(now, UTC).astimezone(self.zone).date().isoformat()


@dataclass(frozen=True)
class Event:
    kind: str
    sender: str
    data_class: DataClass
    ref: str
    summary: str
    proposal: str


@dataclass(frozen=True)
class Message:
    channel: str
    fields: dict[str, str]


@dataclass(frozen=True)
class Handling:
    behaviour: str
    interrupts: bool = False
    prepared: bool = False
    acted: bool = False
    undo_until: float | None = None
    message: Message | None = None


@dataclass
class Attention:
    _digest: dict[str, list[Event]] = field(default_factory=dict)
    _spent: dict[tuple[str, str], int] = field(default_factory=dict)
    _open: dict[str, list[tuple[float, Event]]] = field(default_factory=dict)

    def _to_digest(self, p: PersonAttention, e: Event) -> Handling:
        self._digest.setdefault(p.person, []).append(e)
        return Handling("digest")

    def handle(self, p: PersonAttention, e: Event, *, now: float) -> Handling:
        level = p.level(e.kind)
        if level == 0 or e.kind in p.muted_kinds or e.sender.lower() in p.muted_senders:
            return Handling("ignore")
        if level == 1:
            return self._to_digest(p, e)
        key = (p.person, p.local_day(now))
        if not p.at_work(now) or self._spent.get(key, 0) >= p.budget:
            return self._to_digest(p, e)
        self._spent[key] = self._spent.get(key, 0) + 1
        if e.data_class > p.channel_ceiling:
            fields = {"pointer": "workspace"}
        else:
            fields = {"recognised": e.summary, "source": e.ref, "proposal": e.proposal}
        msg = Message(p.channel, fields)
        if level == 4:  # noqa: PLR2004
            return Handling(BEHAVIOUR[4], True, True, True, now + UNDO_WINDOW_S, msg)
        self._open.setdefault(p.person, []).append((now, e))
        return Handling(BEHAVIOUR[level], True, level == 3, False, None, msg)  # noqa: PLR2004

    def expire_unanswered(self, person: str, *, now: float, after_s: float = 4 * 3600) -> None:
        keep = []
        for asked, e in self._open.get(person, []):
            if now - asked >= after_s:
                self._digest.setdefault(person, []).append(e)
            else:
                keep.append((asked, e))
        self._open[person] = keep

    def answered(self, person: str, ref: str) -> None:
        self._open[person] = [(t, e) for t, e in self._open.get(person, []) if e.ref != ref]

    def digest_for(self, person: str, *, viewer: str | None = None) -> list[Event]:
        if (viewer or person) != person:
            raise PermissionError("recognised events are visible only to the person")
        return list(self._digest.get(person, []))

    def clear_digest(self, person: str, refs: Iterable[str]) -> None:
        drop = set(refs)
        self._digest[person] = [e for e in self._digest.get(person, []) if e.ref not in drop]
