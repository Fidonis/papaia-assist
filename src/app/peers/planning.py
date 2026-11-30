"""Internal scheduling over the typed intents (FA-21).

The proposals come from the free/busy answers of the other assistants: at
least three common times in working hours. Holds are tentative and expire.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.i18n.catalog import translate
from app.peers.reveal import FMT, WorkingHours


@dataclass(frozen=True)
class Hold:
    id: str
    start: str
    minutes: int
    by: str
    expires: datetime
    tentative: bool = True

    def label(self, lang: str) -> str:
        return translate("tentative: appointment being arranged", lang)


@dataclass
class HoldBook:
    hold_hours: int = 48
    active: list[Hold] = field(default_factory=list)

    def hold(self, start: str, minutes: int, *, by: str, now: datetime) -> Hold:
        h = Hold(uuid.uuid4().hex, start, minutes, by, now + timedelta(hours=self.hold_hours))
        self.active.append(h)
        return h

    def sweep(self, now: datetime) -> list[Hold]:
        gone = [h for h in self.active if h.expires <= now]
        self.active = [h for h in self.active if h.expires > now]
        return gone


def propose_times(
    answers: list[list[dict[str, Any]]],
    ask: dict[str, Any],
    *,
    minutes: int,
    hours: WorkingHours,
    step: int = 30,
    want: int = 5,
) -> list[str]:
    busy = [
        (datetime.strptime(str(i["start"]), FMT), datetime.strptime(str(i["end"]), FMT))
        for a in answers
        for i in a
        if i.get("busy", True)
    ]
    lo, hi = datetime.strptime(str(ask["from"]), FMT), datetime.strptime(str(ask["to"]), FMT)
    dur = timedelta(minutes=minutes)
    t = lo
    out: list[str] = []
    while t + dur <= hi and len(out) < want:
        if hours.contains(t, t + dur) and not any(s < t + dur and t < e for s, e in busy):
            out.append(t.strftime(FMT))
        t += timedelta(minutes=step)
    return out
