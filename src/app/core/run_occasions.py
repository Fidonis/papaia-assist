"""Reminders on the end of a Flow run (F-ASS-13, F-ASS-26; ASS-15-A4, ADR 0066).

"Sag mir Bescheid, wenn der Lauf X fertig ist" is a rule with trigger
`anlass` on Flow's catalog entry of runs. Nothing polls for it: the rule waits
for the signed notice Flow delivers to `/hooks/flow` when the run ended
(`kind` `completed`, `data.run`). That notice names the person it is for, so
only a rule of that person on that run falls due; a rule on a run that Flow
never reports to her never fires, and nothing of another person's run is
learnt (Flow decides who is told).

Falling due is a due job at the time the notice came. The reminder is then
delivered like every reminder (`app.core.reminders.deliver`): in the
preferred channel, after quiet hours, once, with the fallback, and with the
reference `{catalog_id: flow.runs, resource_type: run, resource_id}` checked at
delivery. A rule ends with its first delivery, so a repeated or a later notice
about the same run gives no second reminder.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.delivery import Ref
from app.core.flow_notice import Notice, run_id
from app.core.reminders import MAX_ACTIVE, Question, ReminderStore, clean_text, stamp
from app.i18n.catalog import translate

# Flow's catalog entry of runs (ADR 0065) and the kind of resource it names.
CATALOG_ID = "flow.runs"
RESOURCE = "run"
OPERATION = "run_end"
MODE = "einmalig"
CONDITION = "When the run {run} in Flow has ended"
CHANNEL = "Chat"


def reference(run: str) -> Ref:
    return Ref(CATALOG_ID, RESOURCE, run)


def occasion(run: str, now: datetime) -> dict[str, Any]:
    """The stored occasion of a rule on a run (migration 0038)."""
    return {
        "integration": CATALOG_ID,
        "operation": OPERATION,
        "condition": {"run": run},
        "mode": MODE,
        "watermark": stamp(now),
    }


@dataclass(frozen=True)
class RunCard:
    """The card "Erinnerung anlegen?" of a rule on a run: the condition before saving."""

    text: str
    run: str
    id: str = ""

    def as_dict(self, lang: str) -> dict[str, Any]:
        shown: dict[str, Any] = {
            "text": self.text,
            "trigger": "anlass",
            "condition": translate(CONDITION, lang).format(run=self.run),
            "mode": MODE,
            "channel": CHANNEL,
            "structure": {"run": self.run},
        }
        if self.id:
            shown["id"] = self.id
        return shown


def propose(text: str, run: object, *, lang: str) -> RunCard | Question:
    """The card of a rule, or a question; the run is a positive number of Flow."""
    del lang  # the card is drawn in the language of the caller
    clean = clean_text(text)
    if clean is None:
        return Question("ASSIST-REMINDER-TEXT")
    found = run_id(run)
    if not found:
        return Question("ASSIST-OCCASION-RUN")
    return RunCard(clean, found)


async def create(  # noqa: PLR0913 - the confirmed card with its context
    store: ReminderStore,
    owner: str,
    card: RunCard,
    *,
    now: datetime,
    zone: ZoneInfo,
    max_active: int = MAX_ACTIVE,
) -> RunCard:
    """Save the confirmed card; no job is planned until Flow reports the end of the run."""
    saved = await store.create_run_watch(
        owner, card.text, occasion(card.run, now), zone.key, now=now, max_active=max_active
    )
    return RunCard(card.text, card.run, saved.id)


async def notice_arrived(store: ReminderStore, notice: Notice, *, now: datetime) -> list[str]:
    """The rules of the notice's person on its run fall due now; their ids."""
    if not notice.ends_run or not notice.person:
        return []
    return await store.run_ended(notice.person, reference(notice.run), now=now)
