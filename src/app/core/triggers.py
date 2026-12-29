"""Fixed triggers of remembering and reminders (F-ASS-08, F-ASS-12; ASS-47-A1, ASS-47-A2).

A wish to remember or to be reminded is recognised by code from fixed
phrases that open the message, kept in `app/channels/triggers/<kind>.<lang>.txt`;
the model plays no part. For a reminder the time reader of the code
(`app.core.when`) looks for the moment at the start or at the end of the
rest; what it reads fills date and time of the card, otherwise both stay
empty and the person names them. A moment already past is never filled in.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.core.reminders import split_recurrence
from app.core.when import resolve

LISTS = Path(__file__).resolve().parent.parent / "channels" / "triggers"
KINDS = ("erinnern", "merken")
MAX_WORDS = 40
# Words that join the phrase and the content: "Merk dir, dass …", "… an die Rechnung".
_LEADS = {
    "merken": ("dass ", "that "),
    "erinnern": (
        "daran, dass ",
        "daran dass ",
        "daran, ",
        "daran ",
        "dass ",
        "an ",
        "about ",
        "to ",
    ),
}
_PUNCT = " :,;-–—"
_OCCASION = ("wenn ", "sobald ", "falls ", "when ", "once ", "as soon as ")
# An English repetition is not read: the person names the moment, instead of a
# reminder that comes once.
_EVERY = re.compile(
    r"\b(?:every|each) (?:other |single )?(?:day|week|month|year|morning|afternoon|evening|hour|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day)|\b(?:daily|weekly|monthly) at\b"
)
# Forms of the repetition field of the card (ASS-20); the rule names the form first.
FORMS = ("none", "daily", "weekdays", "weekly", "monthly")


@dataclass(frozen=True)
class Wish:
    kind: str  # merken | erinnern
    text: str  # everything after the phrase, as written


@dataclass(frozen=True)
class ReminderFields:
    """What the card "Erinnerung anlegen?" shows: empty date and time if not read."""

    text: str
    date: str  # YYYY-MM-DD on the wall clock of the zone, or ""
    time: str  # HH:MM, or ""
    repeat: str  # one of FORMS


@functools.cache
def phrases(kind: str) -> tuple[str, ...]:
    """The phrases of `kind` from every language's list, longest first."""
    if kind not in KINDS:
        raise ValueError(kind)
    found: set[str] = set()
    for path in sorted(LISTS.glob(f"{kind}.*.txt")):
        for line in path.read_text(encoding="utf-8").splitlines():
            phrase = " ".join(line.split()).lower()
            if phrase and not phrase.startswith("#"):
                found.add(phrase)
    return tuple(sorted(found, key=lambda p: (-len(p), p)))


def _lead(text: str, kind: str) -> str:
    text = text.strip(_PUNCT + " ")
    low = text.lower()
    for lead in _LEADS[kind]:
        if low.startswith(lead):
            return text[len(lead) :].strip(_PUNCT + " ")
    return text


def recognise(text: str) -> Wish | None:
    """The wish a message opens with, or None; the text after the phrase stays as written."""
    clean = " ".join(text.split())
    low = clean.lower()
    if len(low) != len(clean):
        return None
    for kind in KINDS:
        for phrase in phrases(kind):
            if not low.startswith(phrase):
                continue
            rest = clean[len(phrase) :]
            if rest and rest[0] not in _PUNCT:
                continue  # "merkwürdig" is no "merk"
            if kind == "erinnern" and rest.strip(_PUNCT).lower().startswith(_OCCASION):
                # "Erinnere mich, wenn im Archiv …" waits for an occasion, not a time (F-ASS-13).
                return None
            return Wish(kind, rest.strip(_PUNCT) if kind == "erinnern" else _lead(rest, kind))
    return None


def _moment(words: list[str], now: datetime, zone: ZoneInfo) -> tuple[datetime, str] | None:
    """The moment and repetition the time reader reads in `words`, past or not."""
    rest, rule = split_recurrence(" ".join(words).rstrip(".!?"))
    moment = resolve(rest, now=now, zone=zone)
    return None if moment is None else (moment, rule)


def _split(
    words: list[str], now: datetime, zone: ZoneInfo
) -> tuple[str, tuple[datetime, str] | None]:
    """The text without its stretch of time: the longest at the start, else at the end."""
    if _EVERY.search(" ".join(words).lower()):
        return " ".join(words), None
    for cut in range(len(words), 0, -1):
        found = _moment(words[:cut], now, zone)
        if found is not None:
            return " ".join(words[cut:]), found
    for cut in range(1, len(words)):
        found = _moment(words[cut:], now, zone)
        if found is not None:
            return " ".join(words[:cut]), found
    return " ".join(words), None


def reminder_fields(wish: Wish, *, now: datetime, zone: ZoneInfo) -> ReminderFields:
    """Text, date, time and repetition of the card, read by the code alone."""
    words = wish.text.rstrip(".!?").split()[:MAX_WORDS]
    rest, found = _split(words, now, zone)
    text = _lead(rest, "erinnern").rstrip(".!?" + _PUNCT)
    if found is None or found[0] <= now:
        # Not read, or already past: the person names the moment.
        return ReminderFields(text, "", "", "none")
    moment, rule = found
    local = moment.astimezone(zone)
    return ReminderFields(text, f"{local:%Y-%m-%d}", f"{local:%H:%M}", rule.split(":", 1)[0])
