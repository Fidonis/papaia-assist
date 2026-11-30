"""Morning overview and week preview (FA-60, FA-11).

Built only from sources of the person. It names everything that was moved,
with the way back. Time and channel are settings; the timing itself is a
request to the `schedule` provider of Flow (FA-61), never a timer of ours.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_DAYS = {"morning": "1-5", "week": "5"}


@dataclass(frozen=True)
class Item:
    owner: str
    source: str
    text: str


@dataclass(frozen=True)
class Overview:
    person: str
    items: list[Item]
    moved: list[dict[str, str]] = field(default_factory=list)


def build_overview(
    person: str, items: list[Item], *, moved: list[tuple[str, str, str]]
) -> Overview:
    own = [i for i in items if i.owner == person]
    return Overview(person, own, [{"message": m, "to": to, "back_to": frm} for m, frm, to in moved])


@dataclass(frozen=True)
class OverviewSetting:
    person: str
    kind: str  # morning | week
    at: str  # HH:MM local time
    channel: str
    zone: str

    def __post_init__(self) -> None:
        if self.kind not in _DAYS or not _TIME.match(self.at):
            raise ValueError("invalid overview setting")


def schedule_request(s: OverviewSetting) -> dict[str, Any]:
    m = _TIME.match(s.at)
    if m is None:
        raise ValueError("invalid time")
    return {
        "provider": "schedule",
        "cron": f"{int(m[2])} {int(m[1])} * * {_DAYS[s.kind]}",
        "timezone": s.zone,
        "workflow": f"assist.overview.{s.kind}",
        "input": {"person": s.person, "channel": s.channel},
    }
