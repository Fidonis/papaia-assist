"""Reminders by time (F-ASS-12, F-ASS-14, d&a 2.7; ADR 0041).

A sentence of time becomes a card with the moment the time reader resolved,
never one the model named. What cannot be resolved, or lies in the past, gives
a question and stores nothing. Saving checks the limit of active reminders of
the person.

The due service sees jobs `{job_id, kind, due_at}` only. When one is due it
reaches assist-api, which loads reminder and owner by the job and shows one line
in the owner's chat window. Delivery is once per reminder and due time: the
line carries a key derived from both, and a delivered reminder is not delivered
again, so a repeat after a restart changes nothing. A delivery more than 120 s
after the due time says so, with the original due time.

After a restore, `post-restore` marks every open job whose due time lies
before the restore as caught up (ASS-19-A3, ADR 0048): a reminder delivered
after the backup whose journal line is lost is delivered at most once more,
says "caught up" instead of "late", and plans no fallback, so it never comes
twice. Reminders on an occasion wait as `angehalten` until the person grants
her delegation again; the new grant releases them (ASS-19-A4).

While a stop of the organisation or of the owner holds, nothing is delivered
and the job stays; after lifting, the due service catches it up once, late
(F-ASS-29, ASS-34-A2).

The channel follows the person's preference (F-ASS-15, `app.core.delivery`):
due in her quiet hours, a new job at their end delivers once, with the original
due time. Delivered in the preferred channel and not opened within the waiting
time, one fallback job delivers once in the fallback channel; a preferred
channel that cannot take it passes it to the fallback channel at once.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from app.channels.web import WebChat
from app.core.clock import ClockError, describe, to_utc
from app.core.delivery import (
    CHAT,
    MAIL,
    NONE,
    Delivery,
    MailError,
    Ref,
    compose_mail,
    late_line,
    quiet_end,
    source_lines,
)
from app.core.memory import is_resource
from app.core.when import resolve
from app.errors import message
from app.i18n.catalog import translate

# `due` delivers; `fallback` delivers once more in the fallback channel when
# the first delivery was not opened; `retention` deletes an ended reminder
# after its period; `occasion_check` asks the archive for a rule on an
# occasion (ADR 0047). `room_due` and `room_notice` are the jobs of a room
# reminder and of a member's notice that waited for her quiet hours (ADR 0058).
KINDS = ("due", "fallback", "retention", "occasion_check", "room_due", "room_notice")
TEXT_MAX = 500
# Rights labels of a reminder's text (ISB-B06): the person's own words, or
# written after sources were shown (then `refs` names them).
TEXT_PERSONAL, TEXT_SOURCE = "persoenlich", "quelle"
TEXT_LABELS = (TEXT_PERSONAL, TEXT_SOURCE)
# What a mail says instead of a text labelled `quelle` (ASS-17-A5).
SOURCE_TEXT = "A reminder of yours is due. Open the conversation to read it."
# Open reminders per person (message table row 7 of the module: n = 200).
MAX_ACTIVE = 200
LATE_S = 120
# A due event may come this much before the due time (clocks of two services).
EARLY_S = 60
REPLAY_S = 24 * 3600
BATCH = 20
# The list of reminders in the personal area (intent target, F-ASS-12).
LIMIT_LINK = "me:reminder"
LIMIT_HINT = "Under 'Reminders (in My area)', cancel the ones you no longer need."
DELIVERABLE = ("geplant", "verschoben", "faellig")
ACTIVE = (*DELIVERABLE, "zugestellt", "angehalten")
# What counts toward the limit: not yet delivered. A delivered reminder waits
# only for its confirmation (ASSIST-018) and blocks no new one.
OPEN = (*DELIVERABLE, "angehalten")
PROPOSED = ("save", "change", "discard")
SAVED = ("change", "cancel")
LINE = "Reminder: {text}"

# Managing a reminder (ASS-18; d&a 2.7 and 2.9): each action and the states it
# fits. `postpone` moves to a named moment, `snooze` is "in einer Stunde erneut".
ACTIONS: dict[str, tuple[str, ...]] = {
    "change": ("geplant", "verschoben"),
    "postpone": ("geplant", "verschoben", "faellig", "zugestellt"),
    "cancel": ("geplant", "verschoben", "angehalten"),
    "snooze": ("faellig", "zugestellt"),
    "done": ("faellig", "zugestellt"),
    "restore": ("abgesagt",),
}
# The actions a card offers in each state (display table of d&a 2.7).
OFFERED: dict[str, tuple[str, ...]] = {
    "geplant": ("change", "cancel"),
    "verschoben": ("change", "cancel"),
    "angehalten": ("cancel",),
    "faellig": ("done", "snooze"),
    "zugestellt": ("done", "snooze"),
    "abgesagt": ("restore",),
}
ENDED = ("bestaetigt", "abgesagt", "verfallen")
# A rule on an occasion has no time to change or move: it is cancelled or, once
# delivered, done (F-ASS-13).
OCCASION_ACTIONS = ("cancel", "done")
# The operation of a rule on the end of a Flow run (ADR 0066): no check job, a notice.
RUN_END = "run_end"
SNOOZE = timedelta(hours=1)
# Done and cancelled reminders are kept this many days, then deleted (ASS-18-A3).
KEEP_DAYS = 30
KEEP_BOUNDS = (1, 365)
# Repetition (ASS-20): a subset of RFC 5545 RRULE, kept as one short word.
_DAYS = ("mo", "tu", "we", "th", "fr", "sa", "su")
_RULE = re.compile(
    r"none|daily|weekdays|weekly:(?:mo|tu|we|th|fr|sa|su)(?:,(?:mo|tu|we|th|fr|sa|su)){0,6}"
    r"|monthly:(?:[1-9]|[12][0-9]|3[01])"
)
_DE_DAYS = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
_REPEAT = (
    (re.compile(r"^(?:jeden tag|täglich|taeglich)\b\s*"), "daily"),
    (re.compile(r"^(?:werktags|jeden werktag)\b\s*"), "weekdays"),
    (re.compile(r"^jeden monat\b\s*"), "monthly"),
)
_WEEKLY = re.compile(r"^(?:jeden|jede) (" + "|".join(_DE_DAYS) + r")\b")
STATE_LINE = {
    "geplant": "Due on {when}",
    "verschoben": "Due on {when}",
    "angehalten": "Held because the authorisation is missing.",
    "faellig": "Being delivered now.",
    "zugestellt": "Delivered on {delivered} via {channel}",
    "bestaetigt": "Done on {changed}",
    "abgesagt": "Cancelled on {changed}",
    "verfallen": "Did not happen by {changed}",
}
WAITING = "Waiting for the occasion."
CAUGHT_UP = "Caught up after a restore on {delivered} via {channel}"
CHANNELS = {"chat": "Chat", "mail": "Mail"}
# Channel of the preference -> channel as the delivery records it.
RECORDED = {CHAT: "chat", MAIL: "mail"}
LIST_HEAD = "Your reminders:"
# One sentence that there is none, then the example of My area (ASS-46-A4).
LIST_EMPTY = (
    "You have no reminders planned. "
    "Write, for example, 'Remind me tomorrow at 9 about the invoice.'"
)

Outcome = Literal["delivered", "settled", "early", "stopped", "deferred"]
# Whether a stop holds what is done for this person (F-ASS-29).
Stopped = Callable[[str], Awaitable[bool]]


class ReminderError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def check_label(label: str, refs: tuple[Ref, ...]) -> None:
    """A known label; `quelle` only with the sources it names (ValueError otherwise)."""
    if label not in TEXT_LABELS or (label == TEXT_SOURCE and not refs):
        raise ValueError("a reminder labelled quelle names its sources")


@dataclass(frozen=True)
class Question:
    """Asked instead of a guess: nothing is stored."""

    code: str

    def message(self, lang: str) -> str:
        return message(self.code, lang)


@dataclass(frozen=True)
class Card:
    text: str
    due_at: datetime
    zone: str
    actions: tuple[str, ...] = PROPOSED
    id: str = ""
    recurrence: str = "none"

    def as_dict(self, lang: str) -> dict[str, Any]:
        shown: dict[str, Any] = {
            "text": self.text,
            "due_at": stamp(self.due_at),
            "zone": self.zone,
            "when": describe(self.due_at, ZoneInfo(self.zone), lang),
            "actions": list(self.actions),
        }
        if self.id:
            shown["id"] = self.id
        if self.recurrence != "none":
            shown["repeat"] = self.recurrence
        return shown


@dataclass(frozen=True)
class Reminder:
    id: str
    owner: str
    text: str
    due_at: datetime
    tz: str
    state: str = "geplant"
    recurrence: str = "none"
    version: int = 1
    trigger: str = "zeit"
    changed_at: datetime | None = None
    # The last delivery: when, over which channel, and whether it was late.
    delivered_at: datetime | None = None
    channel: str | None = None
    late: bool = False
    # Linked sources by reference only (ASS-17-A1), and when the person last
    # opened a delivery of it in the chat window.
    refs: tuple[Ref, ...] = ()
    opened_at: datetime | None = None
    # The last delivery was caught up after a restore (ASS-19-A3).
    caught_up: bool = False
    # The rights label of the text, set by the code from the context it was
    # written in, never by the model: `quelle` after shown sources (ISB-B06).
    label: str = TEXT_PERSONAL


@dataclass(frozen=True)
class Step:
    """What an action makes of a reminder; the store applies it in one transaction.

    The open jobs of the reminder always go; `schedule` adds a due job at
    `due_at`, `keep_until` a retention job that deletes the ended reminder.
    """

    state: str
    due_at: datetime
    text: str
    recurrence: str
    schedule: bool
    keep_until: datetime | None = None
    # A new zone of the time (empty: the reminder keeps its zone).
    tz: str = ""


@dataclass(frozen=True)
class Listing:
    """The reminders of the person as lines of the conversation (ASS-18-A5)."""

    reminders: tuple[Reminder, ...]

    def text(self, lang: str) -> str:
        if not self.reminders:
            return translate(LIST_EMPTY, lang)
        lines = [translate(LIST_HEAD, lang)]
        lines += [f"- {r.text}: {state_line(r, lang)}" for r in self.reminders]
        return "\n".join(lines)


@dataclass(frozen=True)
class MoveCard:
    """The confirmation card of "Erinnerung verschieben": nothing changes before it."""

    id: str
    text: str
    due_at: datetime
    zone: str
    version: int
    actions: tuple[str, ...] = ("confirm", "discard")

    def as_dict(self, lang: str) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "due_at": stamp(self.due_at),
            "zone": self.zone,
            "when": describe(self.due_at, ZoneInfo(self.zone), lang),
            "actions": list(self.actions),
            "confirm": {
                "action": "postpone",
                "version": self.version,
                "due_at": stamp(self.due_at),
            },
        }


@dataclass(frozen=True)
class Watch:
    """A rule on an occasion as its check sees it: owner, text and the stored occasion."""

    reminder_id: str
    owner: str
    text: str
    tz: str
    occasion: Mapping[str, Any]
    version: int


@dataclass(frozen=True)
class Job:
    """What the due service sees of a reminder: no text, no owner, no reminder id."""

    job_id: str
    kind: str
    due_at: datetime


@dataclass(frozen=True)
class Due:
    reminder_id: str
    owner: str
    text: str
    due_at: datetime
    tz: str
    late: bool
    # 1: the delivery at the due time; 2: the one in the fallback channel.
    attempt: int = 1
    recurrence: str = "none"
    refs: tuple[Ref, ...] = ()
    # For a due time before a restore, delivered after it (ASS-19-A3).
    caught_up: bool = False
    # `quelle`: a mail carries a fixed sentence instead of the text (ASS-17-A5).
    label: str = TEXT_PERSONAL

    @property
    def key(self) -> str:
        """Idempotency key of the delivery: reminder, due time and attempt."""
        return f"reminder:{self.reminder_id}:{stamp(self.due_at)}:{self.attempt}"


Send = Callable[[Job], Awaitable[bool]]


class ReminderStore(Protocol):
    async def create(  # noqa: PLR0913 - one reminder with its parts
        self,
        owner: str,
        text: str,
        due_at: datetime,
        tz: str,
        *,
        max_active: int,
        recurrence: str = "none",
        refs: tuple[Ref, ...] = (),
        label: str = TEXT_PERSONAL,
    ) -> Reminder: ...

    async def active(self, owner: str) -> list[Reminder]: ...

    async def listing(self, owner: str) -> list[Reminder]:
        """Every reminder of the person in every state, with its last delivery."""
        ...

    async def get(self, owner: str, rid: str) -> Reminder | None: ...

    async def apply(
        self, owner: str, rid: str, version: int, step: Step, *, now: datetime
    ) -> Reminder:
        """Apply `step` when the reminder still has `version`; otherwise ReminderError."""
        ...

    async def delete(self, owner: str, rid: str) -> bool: ...

    async def retire(self, job_id: str, now: datetime) -> tuple[Outcome, str | None]:
        """A retention job: delete its reminder if it is still ended; the owner if so."""
        ...

    async def due(self, job_id: str, now: datetime) -> Due | Outcome: ...

    async def fallback(self, job_id: str, now: datetime) -> Due | Outcome:
        """A fallback job: the second delivery, unless the first was opened or acted on."""
        ...

    async def defer(self, due: Due, kind: str, until: datetime) -> None:
        """A job of `kind` at `until` that still serves the original due time of `due`."""
        ...

    async def delivered(  # noqa: PLR0913 - a delivery with what follows it
        self,
        due: Due,
        *,
        channel: str,
        now: datetime,
        next_at: datetime | None = None,
        fallback_at: datetime | None = None,
    ) -> None:
        """Record a delivery; with `next_at` a repeating reminder is planned again,
        with `fallback_at` a fallback job is planned."""
        ...

    async def opened(self, owner: str, shown: Mapping[str, datetime], now: datetime) -> None:
        """The person saw, in the chat window, the line of each reminder for this due time.

        Only the latest delivery of a reminder is opened, and only by the line
        of the due time it serves; a line of an earlier delivery opens nothing.
        `opened_at` is a read mark of the window, not an action: no audit row.
        """
        ...

    async def mail_claim(self, due: Due, now: datetime) -> bool:
        """Claim the mail of this delivery before it goes to the relay.

        False: it went before (or is going), so it is not sent again even when
        recording the delivery failed after the relay took it (ASS-16-A1).
        """
        ...

    async def mail_failed(self, due: Due) -> None:
        """The relay refused the mail: its claim is free for a later attempt."""
        ...

    async def seen(self, webhook_id: str, now: datetime) -> bool: ...

    async def erase(self, owner: str) -> int:
        """Delete every reminder of the person with its jobs and deliveries (ASS-08-A4)."""
        ...

    # -- rules on an occasion (F-ASS-13, ADR 0047) --------------------------------

    async def create_occasion(  # noqa: PLR0913 - one rule with its parts
        self,
        owner: str,
        text: str,
        occasion: Mapping[str, Any],
        tz: str,
        *,
        check_at: datetime,
        max_active: int = MAX_ACTIVE,
    ) -> Reminder:
        """A rule with trigger `anlass` and its first `occasion_check` job at `check_at`."""
        ...

    async def watch(self, job_id: str, now: datetime) -> Watch | Outcome:
        """The rule of a check job, if it is still watching."""
        ...

    async def seen_resource(self, owner: str, rid: str, resource_id: str) -> bool: ...

    async def occasion_delivered(  # noqa: PLR0913 - one line with its marks
        self, w: Watch, resource_id: str, marker: str, *, key: str, now: datetime, end: bool
    ) -> None:
        """Keep the document as seen and the line as delivered; `end`: the rule is done."""
        ...

    async def checked(
        self, w: Watch, *, watermark: str, next_at: datetime | None, now: datetime
    ) -> None:
        """Keep the watermark and, with `next_at`, plan the next check."""
        ...

    async def hold(self, w: Watch, *, now: datetime) -> bool:
        """Hold a watching rule and drop its jobs; False if it was not watching."""
        ...

    async def release_occasions(self, owner: str, *, now: datetime, check_at: datetime) -> int:
        """Her held rules watch again, first checked at `check_at` (ASS-19-A4); the count."""
        ...

    # -- rules on the end of a Flow run (migration 0038, ADR 0066) --------------------

    async def create_run_watch(  # noqa: PLR0913 - one rule with its parts
        self,
        owner: str,
        text: str,
        occasion: Mapping[str, Any],
        tz: str,
        *,
        now: datetime,
        max_active: int = MAX_ACTIVE,
    ) -> Reminder:
        """A rule with trigger `anlass` on a run; it plans no job, the notice does."""
        ...

    async def run_ended(self, owner: str, ref: Ref, *, now: datetime) -> list[str]:
        """Her waiting rules on the run fall due at `now` with the reference; their ids."""
        ...


class TimerJobs(Protocol):
    async def fire_due(self, now: datetime, send: Send, *, limit: int = BATCH) -> int: ...


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_text(text: str) -> str | None:
    """The text of a reminder, or None: one printable line of at most TEXT_MAX characters."""
    text = text.strip()
    if not text or len(text) > TEXT_MAX or not all(ch.isprintable() for ch in text):
        return None
    return text


def propose(
    text: str, expression: str, *, now: datetime, zone: ZoneInfo, recurring: bool = True
) -> Card | Question:
    """The card "Erinnerung anlegen?" of a text and a sentence of time, or a question.

    A sentence that starts with a repetition ("jeden Montag um 8") gives a
    repeating reminder, if the installation allows them (ASS-20).
    """
    clean = clean_text(text)
    if clean is None:
        return Question("ASSIST-REMINDER-TEXT")
    rest, rule = split_recurrence(expression)
    if rule != "none" and not recurring:
        return Question("ASSIST-REMINDER-REPEAT")
    moment = resolve(rest, now=now, zone=zone)
    if moment is None:
        return Question("ASSIST-REMINDER-WHEN")
    if moment <= now:
        return Question("ASSIST-REMINDER-PAST")
    return Card(clean, moment, zone.key, recurrence=complete_rule(rule, moment, zone))


def split_recurrence(expression: str) -> tuple[str, str]:
    """The sentence of time without its repetition, and the repetition.

    "jeden Montag um 8" gives ("montag um 8", "weekly:mo"); "jeden Monat am 1."
    gives "monthly", whose day `complete_rule` takes from the first moment.
    """
    text = " ".join(expression.casefold().split())
    weekly = _WEEKLY.match(text)
    if weekly:
        day = _DAYS[_DE_DAYS.index(weekly.group(1))]
        return text[len("jeden ") if text.startswith("jeden ") else len("jede ") :], f"weekly:{day}"
    for pattern, rule in _REPEAT:
        found = pattern.match(text)
        if found:
            return text[found.end() :], rule
    return text, "none"


def complete_rule(rule: str, first: datetime, zone: ZoneInfo) -> str:
    if rule == "monthly":
        return f"monthly:{first.astimezone(zone).day}"
    return rule


def valid_rule(rule: str) -> bool:
    if not _RULE.fullmatch(rule):
        return False
    if rule.startswith("weekly:"):
        days = rule.removeprefix("weekly:").split(",")
        return len(days) == len(set(days))
    return True


def _matches(day: date, rule: str) -> bool:
    if rule == "daily":
        return True
    if rule == "weekdays":
        return day.weekday() < 5  # noqa: PLR2004
    if rule.startswith("weekly:"):
        return _DAYS[day.weekday()] in rule.removeprefix("weekly:").split(",")
    return rule.startswith("monthly:") and day.day == int(rule.removeprefix("monthly:"))


def _local_moment(day: date, at: time, zone: ZoneInfo) -> datetime:
    """The moment of a wall-clock time; a skipped hour moves on, a doubled one takes the first."""
    local = datetime.combine(day, at)
    try:
        return to_utc(local, zone, fold=0)
    except ClockError:
        return to_utc(local + timedelta(hours=1), zone, fold=0)


def next_due(due_at: datetime, rule: str, zone: ZoneInfo, *, after: datetime) -> datetime | None:
    """The next moment of a repeating reminder after `after`, on the wall clock of `zone`."""
    if rule == "none" or not valid_rule(rule):
        return None
    local = due_at.astimezone(zone)
    day, at = local.date(), local.time().replace(tzinfo=None)
    # Monthly on the 31st skips short months (RFC 5545); two years cover every rule.
    for _ in range(2 * 366):
        day += timedelta(days=1)
        if _matches(day, rule):
            moment = _local_moment(day, at, zone)
            if moment > after:
                return moment
    return None


def from_intent(doc: object, *, now: datetime, zone: ZoneInfo) -> Card | Question | None:
    """The card of the model's intent document `{absicht, text, zeitausdruck}` (d&a 2.2).

    Only the expression is taken; a moment the model names is ignored and the
    time reader resolves the expression. No wish to be reminded gives None.
    """
    if not isinstance(doc, Mapping) or doc.get("absicht") != "erinnern":
        return None
    text, expression = doc.get("text"), doc.get("zeitausdruck")
    if not isinstance(text, str) or not isinstance(expression, str):
        return None
    return propose(text, expression, now=now, zone=zone)


async def create(
    store: ReminderStore,
    owner: str,
    text: str,
    expression: str,
    *,
    now: datetime,
    zone: ZoneInfo,
    max_active: int = MAX_ACTIVE,
    recurring: bool = True,
    refs: tuple[Ref, ...] = (),
) -> Card | Question:
    """Save after confirmation: the card with Ändern and Absagen, a question, or the limit.

    Linked sources are kept as references only, never with a title or content.
    """
    card = propose(text, expression, now=now, zone=zone, recurring=recurring)
    if isinstance(card, Question):
        return card
    saved = await store.create(
        owner,
        card.text,
        card.due_at,
        card.zone,
        max_active=max_active,
        recurrence=card.recurrence,
        refs=refs,
    )
    return Card(saved.text, saved.due_at, saved.tz, SAVED, saved.id, saved.recurrence)


def plan(  # noqa: PLR0913 - an action with what it may change
    r: Reminder,
    action: str,
    *,
    now: datetime,
    due_at: datetime | None = None,
    text: str | None = None,
    recurrence: str | None = None,
    keep_days: int = KEEP_DAYS,
    tz: str = "",
) -> Step:
    """What `action` makes of `r` at `now`, or ReminderError (d&a 2.9, Bedienung).

    Ändern plans anew (new version, new job); Verschieben and "in einer Stunde
    erneut" give `verschoben` with a new job; Absagen and Erledigt end it and
    leave a retention job; Wiederherstellen plans it again, at once if its time
    has passed.
    """
    if action not in ACTIONS:
        raise ReminderError("ASSIST-REMINDER-ACTION")
    if r.state not in ACTIONS[action]:
        raise ReminderError("ASSIST-REMINDER-NOT-NOW")
    keep = now + timedelta(days=keep_days)
    if action in ("cancel", "done"):
        state = "abgesagt" if action == "cancel" else "bestaetigt"
        return Step(state, r.due_at, r.text, r.recurrence, schedule=False, keep_until=keep)
    if action == "restore":
        return Step("geplant", max(r.due_at, now), r.text, r.recurrence, schedule=True)
    if action == "snooze":
        return Step("verschoben", now + SNOOZE, r.text, r.recurrence, schedule=True)
    moment = due_at if due_at is not None else r.due_at
    if moment <= now:
        raise ReminderError("ASSIST-REMINDER-PAST")
    if action == "postpone":
        return Step("verschoben", moment, r.text, r.recurrence, schedule=True)
    clean = r.text if text is None else clean_text(text)
    if clean is None:
        raise ReminderError("ASSIST-REMINDER-TEXT")
    rule = r.recurrence if recurrence is None else recurrence
    if not valid_rule(rule):
        raise ReminderError("ASSIST-REMINDER-REPEAT")
    return Step("geplant", moment, clean, rule, schedule=True, tz=tz)


async def act(  # noqa: PLR0913 - an action with what it may change
    store: ReminderStore,
    owner: str,
    rid: str,
    action: str,
    *,
    version: int,
    now: datetime,
    when: str | None = None,
    due_at: datetime | None = None,
    text: str | None = None,
    recurrence: str | None = None,
    recurring: bool = True,
    keep_days: int = KEEP_DAYS,
    tz: str = "",
) -> Reminder:
    """Manage one reminder of `owner` (ASS-18): the reminder afterwards, or ReminderError.

    `when` is a sentence of time, resolved by the time reader in the zone of
    the reminder; `due_at` a moment already resolved (the confirmation card).
    """
    r = await store.get(owner, rid)
    if r is None:
        raise ReminderError("ASSIST-REMINDER-UNKNOWN")
    if r.version != version:
        raise ReminderError("ASSIST-REMINDER-STALE")
    if r.trigger == "anlass" and action not in OCCASION_ACTIONS:
        raise ReminderError("ASSIST-REMINDER-NOT-NOW")
    if recurrence not in (None, "none") and not recurring:
        raise ReminderError("ASSIST-REMINDER-REPEAT")
    if when is not None:
        due_at = resolve(when, now=now, zone=ZoneInfo(r.tz))
        if due_at is None:
            raise ReminderError("ASSIST-REMINDER-WHEN")
    step = plan(
        r,
        action,
        now=now,
        due_at=due_at,
        text=text,
        recurrence=recurrence,
        keep_days=keep_days,
        tz=tz,
    )
    return await store.apply(owner, rid, version, step, now=now)


def state_line(r: Reminder, lang: str) -> str:
    """The sentence of a reminder's state (display table of d&a 2.7)."""
    zone = ZoneInfo(r.tz)
    if r.trigger == "anlass" and r.state == "geplant":
        return translate(WAITING, lang)
    caught_up = r.state == "zugestellt" and r.caught_up
    line = translate(CAUGHT_UP if caught_up else STATE_LINE.get(r.state, "Unknown state."), lang)
    delivered = describe(r.delivered_at, zone, lang) if r.delivered_at is not None else ""
    changed = describe(r.changed_at, zone, lang) if r.changed_at is not None else ""
    return line.format(
        when=describe(r.due_at, zone, lang),
        delivered=delivered,
        channel=CHANNELS.get(r.channel or "", r.channel or ""),
        changed=changed,
    )


def view(r: Reminder, lang: str) -> dict[str, Any]:
    """One reminder for the list: text, trigger, state, next due, last delivery, actions."""
    return {
        "id": r.id,
        "text": r.text,
        "trigger": r.trigger,
        "state": r.state,
        "due_at": stamp(r.due_at),
        "zone": r.tz,
        "when": describe(r.due_at, ZoneInfo(r.tz), lang),
        "repeat": r.recurrence,
        "version": r.version,
        "line": state_line(r, lang),
        "delivered": None
        if r.delivered_at is None
        else {
            "at": stamp(r.delivered_at),
            "channel": r.channel,
            "late": r.late,
            "caught_up": r.caught_up,
        },
        "actions": offered(r),
    }


def offered(r: Reminder) -> list[str]:
    """The actions a card offers; a rule on an occasion only ends."""
    if r.trigger != "anlass":
        return list(OFFERED.get(r.state, ()))
    return [a for a in OCCASION_ACTIONS if r.state in ACTIONS[a] and a in OFFERED.get(r.state, ())]


async def answer(  # noqa: PLR0913 - the wish with its context
    store: ReminderStore,
    owner: str,
    doc: object,
    *,
    now: datetime,
    zone: ZoneInfo,
    lang: str,
) -> Listing | MoveCard | Question | None:
    """The answer of the conversation to the model's intent document (ASS-18-A5).

    `{absicht: erinnerungen_zeigen}` lists the reminders of the person;
    `{absicht: erinnerung_verschieben, ziel, zeitausdruck}` gives the card that
    asks before anything moves. The moment is the time reader's, the reminder
    the one of the person whose text holds `ziel`; anything else asks back.
    """
    if not isinstance(doc, Mapping):
        return None
    wish = doc.get("absicht")
    if wish == "erinnerungen_zeigen":
        shown = [r for r in await store.listing(owner) if r.state not in ENDED]
        return Listing(tuple(shown))
    if wish != "erinnerung_verschieben":
        return None
    target, expression = doc.get("ziel"), doc.get("zeitausdruck")
    if not isinstance(target, str) or not isinstance(expression, str):
        return Question("ASSIST-REMINDER-WHICH")
    needle = " ".join(target.casefold().split())
    if not needle or len(needle) > TEXT_MAX:
        return Question("ASSIST-REMINDER-WHICH")
    movable = ACTIONS["postpone"]
    found = [
        r for r in await store.listing(owner) if r.state in movable and needle in r.text.casefold()
    ]
    if len(found) != 1:
        return Question("ASSIST-REMINDER-WHICH")
    r = found[0]
    moment = resolve(expression, now=now, zone=zone)
    if moment is None:
        return Question("ASSIST-REMINDER-WHEN")
    if moment <= now:
        return Question("ASSIST-REMINDER-PAST")
    return MoveCard(r.id, r.text, moment, zone.key, r.version)


def delivery_text(due: Due, lang: str) -> str:
    line = translate(LINE, lang).format(text=due.text)
    if not due.late and not due.caught_up:
        return line
    return f"{line}\n{late_line(due.due_at, ZoneInfo(due.tz), lang, caught_up=due.caught_up)}"


def limit_notice(lang: str, limit: int) -> dict[str, str]:
    """The fixed notice of ASS-13-A5 with the configured limit and the way to the list."""
    return {
        "code": "ASSIST-REMINDER-LIMIT",
        "message": message("ASSIST-REMINDER-LIMIT", lang).format(n=limit),
        "hint": translate(LIMIT_HINT, lang),
        "link": LIMIT_LINK,
    }


Delivered = Callable[[str, str], None]


async def _links(delivery: Delivery, owner: str, refs: tuple[Ref, ...]) -> list[str | None]:
    """Each reference checked with the person's rights now; unchecked counts as closed."""
    out: list[str | None] = []
    for ref in refs:
        link = None
        if delivery.refs is not None:
            try:
                link = await delivery.refs.link(owner, ref)
            except Exception:  # noqa: BLE001 - a check that fails never opens a source
                link = None
        out.append(link)
    return out


async def _send(  # noqa: PLR0913 - one delivery in one channel
    channel: str,
    store: ReminderStore,
    chat: WebChat,
    delivery: Delivery,
    due: Due,
    *,
    lang: str,
    now: datetime,
) -> bool | None:
    """Deliver in one channel; False when it cannot take it now, None for a repeat."""
    if channel == CHAT:
        lines = [delivery_text(due, lang)]
        # A call the text was written after is no source to open: no link, no notice.
        if refs := tuple(filter(is_resource, due.refs)):
            lines += source_lines(await _links(delivery, due.owner, refs), lang, refs)
        # The key makes a second line impossible even when the step after is lost.
        line = await chat.add(due.owner, "assistant", "\n".join(lines), due.key)
        return None if line is None else True
    if channel != MAIL or not delivery.mail_ready:
        return False
    assert delivery.addresses is not None and delivery.mailer is not None  # noqa: S101
    assert delivery.mail is not None  # noqa: S101
    to = await delivery.addresses.address(due.owner)
    if not to:
        return False
    zone = ZoneInfo(due.tz)
    marked = due.late or due.caught_up
    late = late_line(due.due_at, zone, lang, caught_up=due.caught_up) if marked else ""
    # The person's text and a link only: no linked source, not even its title.
    # A text written after shown sources is replaced by the fixed sentence (ASS-17-A5).
    text = translate(SOURCE_TEXT, lang) if due.label == TEXT_SOURCE else due.text
    mail = compose_mail(
        delivery.mail,
        to,
        text=text,
        due_at=due.due_at,
        zone=zone,
        late=late,
        lang=lang,
        now=now,
    )
    # Claimed before it goes: a mail the relay took is never sent twice, even
    # when recording the delivery fails after it (ASS-16-A1).
    if not await store.mail_claim(due, now):
        return None
    try:
        await delivery.mailer.send(mail)
    except MailError:
        await store.mail_failed(due)
        return False
    return True


async def deliver(  # noqa: PLR0913
    store: ReminderStore,
    chat: WebChat,
    job: Job,
    *,
    now: datetime,
    stopped: Stopped,
    lang: str = "de",
    delivery: Delivery | None = None,
    delivered_to: Delivered | None = None,
    retired_for: Callable[[str], None] | None = None,
    receipt: Callable[[Due], object] | None = None,
    deferred_for: Callable[[str], None] | None = None,
) -> Outcome:
    """Deliver a due reminder to its owner, once per channel and due time.

    `settled`: nothing to deliver now or ever (unknown job, finished reminder,
    delivered or opened before); the due service marks the job. `early`: the
    time has not come; the job stays. `stopped`: a stop holds the owner, whom
    the store names; the job stays. `deferred`: quiet hours; a new job at their
    end replaces this one. `delivered_to` learns owner and channel of each
    delivery. `receipt` writes the delivery to the erasure journal before it is
    shown, so a restore does not show it twice (ASS-19-A3); when it fails,
    nothing is shown and the job stays.
    """
    delivery = delivery or Delivery()
    if job.kind == "retention":
        outcome, owner = await store.retire(job.job_id, now)
        if owner is not None and retired_for is not None:
            retired_for(owner)
        return outcome
    first = job.kind == "due"
    due = await (store.due if first else store.fallback)(job.job_id, now)
    if isinstance(due, str):
        return due
    if await stopped(due.owner):
        return "stopped"
    prefs = await delivery.prefs_of(due.owner)
    zone = ZoneInfo(prefs.time_zone or due.tz)
    until = quiet_end(now, prefs, zone)
    if until is not None:
        # Nothing in any channel before the end of the quiet hours (ASS-16-A3).
        await store.defer(due, job.kind, until)
        if deferred_for is not None:
            deferred_for(due.owner)
        return "deferred"
    if receipt is not None:
        receipt(due)
    fallback = [] if prefs.fallback == NONE else [prefs.fallback]
    used, shown = "", False
    for channel in [prefs.preferred, *fallback] if first else fallback:
        sent = await _send(channel, store, chat, delivery, due, lang=lang, now=now)
        if sent is not False:
            used, shown = channel, sent is True
            break
    if not used:
        # Only a fallback can find no channel: the first delivery stands.
        return "settled"
    # A repeating reminder is planned again for its next moment (ASS-20-A1).
    next_at = next_due(due.due_at, due.recurrence, ZoneInfo(due.tz), after=now) if first else None
    # A delivery caught up after a restore is the one more delivery: no fallback.
    waits = first and used == prefs.preferred and bool(fallback) and not due.caught_up
    fallback_at = now + timedelta(minutes=prefs.fallback_after) if waits else None
    await store.delivered(
        due, channel=RECORDED[used], now=now, next_at=next_at, fallback_at=fallback_at
    )
    if delivered_to is not None and shown:
        delivered_to(due.owner, RECORDED[used])
    return "delivered"


@dataclass
class _JobRow:
    reminder_id: str
    kind: str
    due_at: datetime
    fired_at: datetime | None = None
    # The due time of the reminder the job delivers for, when it runs later
    # (quiet hours, fallback); None: its own `due_at`.
    serves: datetime | None = None
    # Serves a due time before a restore (`post-restore`, ASS-19-A3).
    caught_up: bool = False


@dataclass
class MemoryReminders:
    """Reminders, jobs, deliveries and seen webhook ids of one process.

    The tables of migration 0018 keep the same contract in assist-db
    (`app.db.reminders`); there a job in work is a row lock of the due service,
    here a claim that ends with the round, also when the round fails.
    """

    _reminders: dict[str, Reminder] = field(default_factory=dict)
    _jobs: dict[str, _JobRow] = field(default_factory=dict)
    _claimed: set[str] = field(default_factory=set)
    # Key of each delivery -> when it was made.
    _deliveries: dict[str, datetime] = field(default_factory=dict)
    # Mail key of a delivery -> claimed (True) or refused by the relay (False).
    _mail: dict[str, bool] = field(default_factory=dict)
    _seen: dict[str, datetime] = field(default_factory=dict)
    # Rules on an occasion and the documents each one has shown (migration 0024).
    _occasions: dict[str, dict[str, Any]] = field(default_factory=dict)
    _resources: dict[str, set[str]] = field(default_factory=dict)

    async def create(  # noqa: PLR0913 - one reminder with its parts
        self,
        owner: str,
        text: str,
        due_at: datetime,
        tz: str,
        *,
        max_active: int,
        recurrence: str = "none",
        refs: tuple[Ref, ...] = (),
        label: str = TEXT_PERSONAL,
    ) -> Reminder:
        check_label(label, refs)
        mine = [r for r in self._reminders.values() if r.owner == owner and r.state in OPEN]
        if len(mine) >= max_active:
            raise ReminderError("ASSIST-REMINDER-LIMIT")
        reminder = Reminder(
            uuid.uuid4().hex,
            owner,
            text,
            due_at,
            tz,
            recurrence=recurrence,
            refs=refs,
            label=label,
        )
        self._reminders[reminder.id] = reminder
        self._jobs[uuid.uuid4().hex] = _JobRow(reminder.id, "due", due_at)
        return reminder

    async def active(self, owner: str) -> list[Reminder]:
        mine = [r for r in self._reminders.values() if r.owner == owner and r.state in ACTIVE]
        return sorted(mine, key=lambda r: r.due_at)

    async def listing(self, owner: str) -> list[Reminder]:
        mine = [r for r in self._reminders.values() if r.owner == owner]
        return sorted(mine, key=lambda r: (r.due_at, r.id))

    async def get(self, owner: str, rid: str) -> Reminder | None:
        r = self._reminders.get(rid)
        return r if r is not None and r.owner == owner else None

    def _drop_open_jobs(self, rid: str) -> None:
        self._jobs = {
            j: row
            for j, row in self._jobs.items()
            if row.reminder_id != rid or row.fired_at is not None
        }

    async def apply(
        self, owner: str, rid: str, version: int, step: Step, *, now: datetime
    ) -> Reminder:
        r = await self.get(owner, rid)
        if r is None:
            raise ReminderError("ASSIST-REMINDER-UNKNOWN")
        if r.version != version:
            raise ReminderError("ASSIST-REMINDER-STALE")
        self._drop_open_jobs(rid)
        changed = replace(
            r,
            state=step.state,
            due_at=step.due_at,
            text=step.text,
            recurrence=step.recurrence,
            tz=step.tz or r.tz,
            version=r.version + 1,
            changed_at=now,
        )
        self._reminders[rid] = changed
        if step.schedule:
            self._jobs[uuid.uuid4().hex] = _JobRow(rid, "due", step.due_at)
        if step.keep_until is not None:
            self._jobs[uuid.uuid4().hex] = _JobRow(rid, "retention", step.keep_until)
        return changed

    async def delete(self, owner: str, rid: str) -> bool:
        if await self.get(owner, rid) is None:
            return False
        del self._reminders[rid]
        self._jobs = {j: row for j, row in self._jobs.items() if row.reminder_id != rid}
        self._deliveries = {k: t for k, t in self._deliveries.items() if k.split(":")[1] != rid}
        self._mail = {k: v for k, v in self._mail.items() if k.split(":")[1] != rid}
        self._occasions.pop(rid, None)
        self._resources.pop(rid, None)
        return True

    async def retire(self, job_id: str, now: datetime) -> tuple[Outcome, str | None]:
        row = self._jobs.get(job_id)
        if row is None or row.kind != "retention":
            return "settled", None
        if row.due_at > now + timedelta(seconds=EARLY_S):
            return "early", None
        r = self._reminders.get(row.reminder_id)
        if r is None or r.state not in ENDED:
            return "settled", None
        await self.delete(r.owner, r.id)
        return "settled", r.owner

    async def fire_due(self, now: datetime, send: Send, *, limit: int = BATCH) -> int:
        open_jobs = [
            (row.due_at, jid)
            for jid, row in self._jobs.items()
            if row.fired_at is None and row.due_at <= now and jid not in self._claimed
        ]
        picked = [jid for _, jid in sorted(open_jobs)[:limit]]
        self._claimed.update(picked)
        fired = 0
        try:
            for jid in picked:
                row = self._jobs.get(jid)
                if row is None:
                    continue
                if await send(Job(jid, row.kind, row.due_at)):
                    # A retention job may have taken its row with it.
                    if jid in self._jobs:
                        self._jobs[jid].fired_at = now
                    fired += 1
        finally:
            self._claimed.difference_update(picked)
        return fired

    def _due_of(self, row: _JobRow, now: datetime, attempt: int) -> Due | None:
        r = self._reminders.get(row.reminder_id)
        serves = row.serves or row.due_at
        if r is None:
            return None
        # The fallback is planned, not late: it names the due time anyway.
        late = attempt == 1 and (now - serves).total_seconds() > LATE_S
        return Due(
            r.id,
            r.owner,
            r.text,
            serves,
            r.tz,
            late,
            attempt=attempt,
            recurrence=r.recurrence,
            refs=r.refs,
            caught_up=row.caught_up,
            label=r.label,
        )

    async def due(self, job_id: str, now: datetime) -> Due | Outcome:
        row = self._jobs.get(job_id)
        if row is None or row.kind != "due":
            return "settled"
        if row.due_at > now + timedelta(seconds=EARLY_S):
            return "early"
        r = self._reminders.get(row.reminder_id)
        due = self._due_of(row, now, 1)
        # A job of an older time (changed meanwhile) delivers nothing.
        if r is None or due is None or r.due_at != due.due_at:
            return "settled"
        if r.state not in DELIVERABLE or due.key in self._deliveries:
            return "settled"
        return due

    async def fallback(self, job_id: str, now: datetime) -> Due | Outcome:
        row = self._jobs.get(job_id)
        if row is None or row.kind != "fallback":
            return "settled"
        if row.due_at > now + timedelta(seconds=EARLY_S):
            return "early"
        r = self._reminders.get(row.reminder_id)
        first, due = self._due_of(row, now, 1), self._due_of(row, now, 2)
        if r is None or first is None or due is None or due.key in self._deliveries:
            return "settled"
        at = self._deliveries.get(first.key)
        # Opened, done, snoozed or changed since the first delivery: nothing more.
        if at is None or r.state in ENDED or (r.changed_at is not None and r.changed_at > at):
            return "settled"
        if r.opened_at is not None and r.opened_at >= at:
            return "settled"
        return due

    async def defer(self, due: Due, kind: str, until: datetime) -> None:
        self._jobs[uuid.uuid4().hex] = _JobRow(
            due.reminder_id, kind, until, serves=due.due_at, caught_up=due.caught_up
        )

    async def delivered(  # noqa: PLR0913 - a delivery with what follows it
        self,
        due: Due,
        *,
        channel: str,
        now: datetime,
        next_at: datetime | None = None,
        fallback_at: datetime | None = None,
    ) -> None:
        self._deliveries.setdefault(due.key, now)
        r = self._reminders.get(due.reminder_id)
        if r is None:
            return
        # A delivery is a change of the reminder: a card read before it is stale.
        last = replace(r, delivered_at=now, channel=channel, late=due.late, caught_up=due.caught_up)
        shown = replace(last, version=r.version + 1)
        if due.attempt > 1:
            # The fallback delivery changes nothing else of the reminder.
            self._reminders[r.id] = last
            return
        if fallback_at is not None:
            self._jobs[uuid.uuid4().hex] = _JobRow(r.id, "fallback", fallback_at, serves=due.due_at)
        if next_at is None:
            self._reminders[r.id] = replace(shown, state="zugestellt", changed_at=now)
            return
        self._reminders[r.id] = replace(shown, state="geplant", due_at=next_at, changed_at=now)
        self._jobs[uuid.uuid4().hex] = _JobRow(r.id, "due", next_at)

    async def opened(self, owner: str, shown: Mapping[str, datetime], now: datetime) -> None:
        for rid, due_at in shown.items():
            r = self._reminders.get(rid)
            if r is None or r.owner != owner:
                continue
            mine = [(at, k) for k, at in self._deliveries.items() if k.split(":")[1] == rid]
            if not mine:
                continue
            at, latest = max(mine)
            if not latest.startswith(f"reminder:{rid}:{stamp(due_at)}:"):
                continue
            if r.opened_at is None or r.opened_at < at:
                self._reminders[rid] = replace(r, opened_at=now)

    async def mail_claim(self, due: Due, now: datetime) -> bool:
        del now
        key = f"{due.key}:mail"
        if self._mail.get(key) is True:
            return False
        self._mail[key] = True
        return True

    async def mail_failed(self, due: Due) -> None:
        key = f"{due.key}:mail"
        if key in self._mail:
            self._mail[key] = False

    async def erase(self, owner: str) -> int:
        mine = {rid for rid, r in self._reminders.items() if r.owner == owner}
        for rid in mine:
            del self._reminders[rid]
        self._jobs = {j: row for j, row in self._jobs.items() if row.reminder_id not in mine}
        self._deliveries = {
            k: t for k, t in self._deliveries.items() if k.split(":")[1] not in mine
        }
        self._mail = {k: v for k, v in self._mail.items() if k.split(":")[1] not in mine}
        for rid in mine:
            self._occasions.pop(rid, None)
            self._resources.pop(rid, None)
        return len(mine)

    async def create_occasion(  # noqa: PLR0913 - one rule with its parts
        self,
        owner: str,
        text: str,
        occasion: Mapping[str, Any],
        tz: str,
        *,
        check_at: datetime,
        max_active: int = MAX_ACTIVE,
    ) -> Reminder:
        mine = [r for r in self._reminders.values() if r.owner == owner and r.state in OPEN]
        if len(mine) >= max_active:
            raise ReminderError("ASSIST-REMINDER-LIMIT")
        reminder = Reminder(uuid.uuid4().hex, owner, text, check_at, tz, trigger="anlass")
        self._reminders[reminder.id] = reminder
        self._occasions[reminder.id] = dict(occasion)
        self._jobs[uuid.uuid4().hex] = _JobRow(reminder.id, "occasion_check", check_at)
        return reminder

    async def create_run_watch(  # noqa: PLR0913 - one rule with its parts
        self,
        owner: str,
        text: str,
        occasion: Mapping[str, Any],
        tz: str,
        *,
        now: datetime,
        max_active: int = MAX_ACTIVE,
    ) -> Reminder:
        mine = [r for r in self._reminders.values() if r.owner == owner and r.state in OPEN]
        if len(mine) >= max_active:
            raise ReminderError("ASSIST-REMINDER-LIMIT")
        reminder = Reminder(uuid.uuid4().hex, owner, text, now, tz, trigger="anlass")
        self._reminders[reminder.id] = reminder
        self._occasions[reminder.id] = dict(occasion)
        return reminder

    def _on_run(self, rid: str) -> bool:
        return self._occasions.get(rid, {}).get("operation") == RUN_END

    async def run_ended(self, owner: str, ref: Ref, *, now: datetime) -> list[str]:
        waiting = [
            r
            for r in self._reminders.values()
            if r.owner == owner
            and r.trigger == "anlass"
            and r.state == "geplant"
            and self._on_run(r.id)
            and self._occasions[r.id]["condition"] == {"run": ref.resource_id}
        ]
        for r in waiting:
            self._drop_open_jobs(r.id)
            self._reminders[r.id] = replace(
                r, state="faellig", due_at=now, refs=(ref,), changed_at=now, version=r.version + 1
            )
            self._jobs[uuid.uuid4().hex] = _JobRow(r.id, "due", now)
        return [r.id for r in waiting]

    async def watch(self, job_id: str, now: datetime) -> Watch | Outcome:
        row = self._jobs.get(job_id)
        if row is None or row.kind != "occasion_check":
            return "settled"
        if row.due_at > now + timedelta(seconds=EARLY_S):
            return "early"
        r = self._reminders.get(row.reminder_id)
        if r is None or r.state != "geplant" or r.due_at != row.due_at:
            return "settled"
        return Watch(r.id, r.owner, r.text, r.tz, dict(self._occasions[r.id]), r.version)

    async def seen_resource(self, owner: str, rid: str, resource_id: str) -> bool:
        if await self.get(owner, rid) is None:
            return False
        return resource_id in self._resources.get(rid, set())

    async def occasion_delivered(  # noqa: PLR0913 - one line with its marks
        self, w: Watch, resource_id: str, marker: str, *, key: str, now: datetime, end: bool
    ) -> None:
        del marker  # assist-db keeps it; one entry per document is what counts here
        r = self._reminders.get(w.reminder_id)
        if r is None or r.owner != w.owner:
            return
        self._resources.setdefault(r.id, set()).add(resource_id)
        self._deliveries.setdefault(key, now)
        shown = replace(r, delivered_at=now, channel="chat", late=False, caught_up=False)
        if end:
            self._drop_open_jobs(r.id)
            shown = replace(shown, state="zugestellt", changed_at=now, version=r.version + 1)
        self._reminders[r.id] = shown

    async def checked(
        self, w: Watch, *, watermark: str, next_at: datetime | None, now: datetime
    ) -> None:
        del now
        r = self._reminders.get(w.reminder_id)
        if r is None or r.owner != w.owner:
            return
        self._occasions[r.id]["watermark"] = watermark
        if next_at is None or r.state != "geplant":
            return
        self._reminders[r.id] = replace(r, due_at=next_at)
        self._jobs[uuid.uuid4().hex] = _JobRow(r.id, "occasion_check", next_at)

    async def hold(self, w: Watch, *, now: datetime) -> bool:
        r = self._reminders.get(w.reminder_id)
        if r is None or r.owner != w.owner or r.state != "geplant":
            return False
        self._drop_open_jobs(r.id)
        self._reminders[r.id] = replace(
            r, state="angehalten", changed_at=now, version=r.version + 1
        )
        return True

    async def owners(self) -> frozenset[str]:
        """Persons with a reminder: the candidates of a journal line after a restore."""
        return frozenset(r.owner for r in self._reminders.values())

    async def hold_occasions(self, now: datetime) -> int:
        """After a restore: reminders by occasion wait for a renewed delegation (ASS-19-A4)."""
        # A rule on a run needs no delegation: only a signed notice of Flow moves it.
        held = [
            r
            for r in self._reminders.values()
            if r.trigger == "anlass" and r.state in DELIVERABLE and not self._on_run(r.id)
        ]
        for r in held:
            self._drop_open_jobs(r.id)
            self._reminders[r.id] = replace(
                r, state="angehalten", changed_at=now, version=r.version + 1
            )
        return len(held)

    async def catch_up(self, now: datetime) -> int:
        """After a restore: open jobs for a due time before `now` deliver as caught up."""
        marked: set[str] = set()
        for row in self._jobs.values():
            serves = row.serves or row.due_at
            if row.fired_at is not None or serves > now or not self._may_deliver(row, serves):
                continue
            row.caught_up = True
            marked.add(row.reminder_id)
        return len(marked)

    def _may_deliver(self, row: _JobRow, serves: datetime) -> bool:
        """A due job of the current due time, or a fallback not yet delivered."""
        r = self._reminders.get(row.reminder_id)
        if r is None:
            return False
        if row.kind == "due":
            return r.state in DELIVERABLE and r.due_at == serves
        key = f"reminder:{r.id}:{stamp(serves)}:2"
        return row.kind == "fallback" and key not in self._deliveries

    async def release_occasions(self, owner: str, *, now: datetime, check_at: datetime) -> int:
        held = [
            r
            for r in self._reminders.values()
            if r.owner == owner and r.trigger == "anlass" and r.state == "angehalten"
        ]
        for r in held:
            self._drop_open_jobs(r.id)
            self._reminders[r.id] = replace(
                r, state="geplant", due_at=check_at, changed_at=now, version=r.version + 1
            )
            self._jobs[uuid.uuid4().hex] = _JobRow(r.id, "occasion_check", check_at)
        return len(held)

    async def seen(self, webhook_id: str, now: datetime) -> bool:
        self._seen = {k: t for k, t in self._seen.items() if (now - t).total_seconds() < REPLAY_S}
        if webhook_id in self._seen:
            return True
        self._seen[webhook_id] = now
        return False
