"""Follow-ups on sent mail (FA-15).

The reader marks a sent mail with a recognisable expectation and a due time;
code keeps the list. When the time has passed without an answer in the thread,
one hint with a prepared draft appears for the person, and only for them.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Hint:
    person: str
    sent: str
    thread: str
    draft: bool = True


@dataclass
class _Tracked:
    person: str
    sent: str
    thread: str
    due_at: float
    hinted: bool = False


@dataclass
class FollowUps:
    _items: list[_Tracked] = field(default_factory=list)
    _answered: set[str] = field(default_factory=set)

    def track(self, person: str, *, sent: str, thread: str, due: float, sent_at: float) -> None:
        self._items.append(_Tracked(person, sent, thread, sent_at + due))

    def answered(self, *, thread: str) -> None:
        self._answered.add(thread)

    def due(self, person: str, *, now: float) -> list[Hint]:
        out = []
        for it in self._items:
            if it.person != person or it.hinted or it.thread in self._answered:
                continue
            if it.due_at <= now:
                it.hinted = True
                out.append(Hint(person, it.sent, it.thread))
        return out
