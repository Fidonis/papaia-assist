"""Meeting assistant (FA-32, L9).

Agenda items are collected by call in the room, recognised in code; the
agenda is a draft for the chair. The minutes draft goes to the wiki only
through the reviewed workflow `meeting-minutes` (SE-23); tasks are handed
out only after the minutes were approved, each as its own workflow. The
model route follows the data class of the room (AR-12): a confidential room
uses local models only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.core.content import DataClass
from app.i18n.catalog import translate
from app.models.policy import ModelPolicy, ModelRoute

_CALL = re.compile(
    r"^\s*(?:auf die tagesordnung|tagesordnung|top|agenda item|agenda)"
    r"\s*[:\-–]\s*(?P<item>\S.{0,198})$",
    re.IGNORECASE,
)
MAX_ITEMS = 30


class MeetingError(ValueError):
    code = "ASSIST-MEETING-ORDER"


@dataclass(frozen=True)
class AgendaItem:
    text: str
    by: str


@dataclass
class Meeting:
    room: str
    data_class: DataClass
    members: frozenset[str]
    chair: str
    items: list[AgendaItem] = field(default_factory=list)

    def collect(self, text: str, *, sender: str) -> AgendaItem | None:
        m = _CALL.match(text)
        if m is None or sender not in self.members or len(self.items) >= MAX_ITEMS:
            return None
        item = AgendaItem(m.group("item").strip(), sender)
        if any(i.text.casefold() == item.text.casefold() for i in self.items):
            return None
        self.items.append(item)
        return item

    def agenda_draft(self, lang: str) -> str:
        head = translate("Draft agenda", lang)
        lines = [f"{n}. {i.text} ({i.by})" for n, i in enumerate(self.items, 1)]
        return "\n".join([head, *lines])

    def draft_route(self, policy: ModelPolicy, *, prefer: str) -> ModelRoute:
        return policy.choose(self.data_class, prefer=prefer)

    def minutes_run(self, *, principal: str, target: str, text: str) -> dict[str, Any]:
        return {
            "workflow": "meeting-minutes",
            "input": {"principal": principal, "target": target, "new": text},
            "data_class": self.data_class.name.lower(),
        }

    def task_runs(
        self, tasks: list[tuple[str, str]], *, minutes_approved: bool
    ) -> list[dict[str, Any]]:
        if not minutes_approved:
            raise MeetingError("tasks are handed out only after the minutes were approved")
        return [
            {
                "workflow": "task-handout",
                "input": {
                    "principal": self.chair,
                    "person": person,
                    "task": task,
                    "room": self.room,
                },
            }
            for person, task in tasks
            if person in self.members
        ]
