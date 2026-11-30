"""Emergency stop on six scopes (FA-73, NF-06, F-ASS-29).

A stop is a governance event. The gate asks `active_for` on every decision;
the database-backed registry refreshes at least every two seconds, so a stop
takes effect well within ten seconds.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from app.core.governance import Chain
from app.core.halt import SCOPE as HALT_SCOPE

# `installation` is the stop of the organisation; `person` holds only what is
# done for that person (ASS-34-A4).
SCOPES = ("installation", "channel", "assistant", "action", "grant", "person")


@dataclass(frozen=True)
class StopTarget:
    channel: str
    assistant: str
    action: str
    grant: str | None = None
    person: str | None = None


def wanted(t: StopTarget) -> set[tuple[str, str]]:
    """The (scope, value) pairs that hold `t`."""
    out = {
        ("installation", "*"),
        ("channel", t.channel),
        ("assistant", t.assistant),
        ("action", t.action),
    }
    if t.grant:
        out.add(("grant", t.grant))
    if t.person:
        out.add(("person", t.person))
    return out


class StopRegistry:
    def __init__(self, chain: Chain) -> None:
        self.chain = chain
        self._active: set[tuple[str, str]] = set()

    def set(self, scope: str, value: str, *, by: str) -> None:
        if scope not in SCOPES:
            raise ValueError(f"unknown stop scope {scope}")
        self._active.add((scope, value))
        self.chain.append("stop.set", actor=by, subject=scope, facts={"value": value})

    def lift(self, scope: str, value: str, *, by: str) -> None:
        self._active.discard((scope, value))
        self.chain.append("stop.lifted", actor=by, subject=scope, facts={"value": value})

    def active(self) -> frozenset[tuple[str, str]]:
        return frozenset(self._active)

    def active_for(self, t: StopTarget) -> frozenset[str]:
        hold = wanted(t)
        return frozenset(scope for scope, value in self._active if (scope, value) in hold)


class Halt(Protocol):
    def halted(self) -> bool: ...


Read = Callable[[StopTarget], Awaitable[frozenset[str]]]
Check = Callable[[str], Awaitable[frozenset[str]]]


def stop_check(
    read: Read, halt: Halt | None, *, channel: str, assistant: str, person: str | None = None
) -> Check:
    """The scopes that hold an action of this assistant, asked before each step (F-ASS-29).

    The platform halt is asked first and needs no database (PLT-61-A2); the
    person's own stop holds only her assistant (ASS-34-A4). Stops that cannot
    be read hold everything.
    """

    async def check(action: str) -> frozenset[str]:
        found: set[str] = set()
        if halt is not None and halt.halted():
            found.add(HALT_SCOPE)
        target = StopTarget(channel=channel, assistant=assistant, action=action, person=person)
        try:
            found |= set(await read(target))
        except Exception:  # noqa: BLE001 - stops that cannot be read count as a stop
            found.add("installation")
        return frozenset(found)

    return check
