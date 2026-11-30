"""Delivery of a due reminder: preferred channel, fallback and quiet hours (F-ASS-15).

The person chooses channels and quiet hours once, in the personal area of the
platform; the assistant only reads them (`svc-assist-notify`, D-02) and keeps
no channel setting of its own (ASS-16-A4). The answer holds exactly the five
notification fields; anything else is refused and the delivery falls back to
the chat window alone.

A mail carries the person's own text, the due time and a link into the chat
window, never the title or content of a linked source (ASS-17-A4, KE-25). A
linked source is checked with the person's rights at delivery: what she can no
longer open is replaced by a fixed notice (ASS-17-A2).
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from papaia_kit.ui.mail import MailInputError, render_notification

from app.core.clock import describe
from app.i18n.catalog import translate

CHAT = "chat_window"
MAIL = "mail"
CHANNELS = (CHAT, MAIL)
NONE = "none"
FALLBACK_AFTER = (2, 5, 10, 30, 60)
# Day keys of the personal area (modul-me MF-12): Monday first.
DAYS = ("mo", "di", "mi", "do", "fr", "sa", "so")
FIELDS = frozenset(
    {"preferred_channel", "fallback_channel", "fallback_after", "quiet_hours", "time_zone"}
)
QUIET_KEYS = frozenset({"enabled", "start", "end", "days"})
ZONE_MAX = 64
SUBJECT_TEXT = 60
# Seconds a read preference may be used (D-02, RE-08).
PREFS_TTL_S = 300
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")

# Texts of the line and the mail; English is the source, German in the catalogue.
UNREACHABLE = "A linked source is no longer accessible to you."
SOURCE_LINE = "Linked source: {link}"
# References a module gave the person in its own signed notice: named by id.
NAMED_REFS = {"flow.runs": "Reference: run {id} in Flow"}
# The module as the kit's mail template names it ("Aus Assistant").
MODULE = "Assistant"
MAIL_LANGS = ("de", "en")
MAIL_BODY_CHARS = 300
DUE_LINE = "Due: {when}"
LATE_LINE = "Delivered late; it was due {when}."
# A delivery after a restore for a due time before it (ASS-19-A3, ADR 0048).
CAUGHT_UP_LINE = "Caught up after a restore; it was due {when}."


class PrefsError(ValueError):
    """The answer of the preference store is not exactly the five notification fields."""


class MailError(RuntimeError):
    """The mail could not be handed to the relay; the fallback channel takes over."""


@dataclass(frozen=True)
class Quiet:
    start: time
    end: time
    days: frozenset[int]


@dataclass(frozen=True)
class Prefs:
    preferred: str = CHAT
    fallback: str = NONE
    fallback_after: int = 10
    quiet: Quiet | None = None
    # Empty: the zone of the reminder.
    time_zone: str = ""


# Without a readable preference only the chat window is used: no mail goes out
# on a guess.
CHAT_ONLY = Prefs()


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _quiet(value: object) -> Quiet | None:
    if not isinstance(value, Mapping) or set(value) != QUIET_KEYS:
        raise PrefsError("quiet_hours")
    enabled, start, end, days = value["enabled"], value["start"], value["end"], value["days"]
    if not isinstance(enabled, bool) or not isinstance(days, list):
        raise PrefsError("quiet_hours")
    if not all(isinstance(t, str) and _TIME.fullmatch(t) for t in (start, end)) or start == end:
        raise PrefsError("quiet_hours")
    if not all(isinstance(d, str) and d in DAYS for d in days) or len(set(days)) != len(days):
        raise PrefsError("quiet_hours")
    if not enabled or not days:
        return None
    return Quiet(
        time.fromisoformat(start), time.fromisoformat(end), frozenset(map(DAYS.index, days))
    )


def parse_prefs(doc: object) -> Prefs:
    """The five notification fields, each checked; unknown or missing fields are refused."""
    if not isinstance(doc, Mapping) or set(doc) != FIELDS:
        raise PrefsError("fields")
    preferred, fallback, after = (
        doc["preferred_channel"],
        doc["fallback_channel"],
        doc["fallback_after"],
    )
    if preferred not in CHANNELS or fallback not in (*CHANNELS, NONE) or fallback == preferred:
        raise PrefsError("channel")
    if not _is_int(after) or after not in FALLBACK_AFTER:
        raise PrefsError("fallback_after")
    zone = doc["time_zone"]
    if not isinstance(zone, str) or not 0 < len(zone) <= ZONE_MAX:
        raise PrefsError("time_zone")
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise PrefsError("time_zone") from None
    return Prefs(str(preferred), str(fallback), after, _quiet(doc["quiet_hours"]), zone)


def _at(day: date, at: time, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, at, tzinfo=zone).astimezone(UTC)


def quiet_end(moment: datetime, prefs: Prefs, zone: ZoneInfo) -> datetime | None:
    """The end of the quiet hours `moment` falls into, or None outside them.

    Quiet hours start on each listed day at `start` and run to `end`, the next
    morning when `end` is before `start` (PLT-84-A5).
    """
    quiet = prefs.quiet
    if quiet is None:
        return None
    local = moment.astimezone(zone).date()
    for day in (local - timedelta(days=1), local):
        if day.weekday() not in quiet.days:
            continue
        begin = _at(day, quiet.start, zone)
        end_day = day if quiet.end > quiet.start else day + timedelta(days=1)
        end = _at(end_day, quiet.end, zone)
        if begin <= moment < end:
            return end
    return None


@dataclass(frozen=True)
class Ref:
    """A linked source by reference only: never its title or content (ASS-17-A1)."""

    catalog_id: str
    resource_type: str
    resource_id: str

    def to_json(self) -> dict[str, str]:
        return {
            "catalog_id": self.catalog_id,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
        }


REFS_MAX = 3
_REF_KEYS = frozenset({"catalog_id", "resource_type", "resource_id"})
_REF_PART = {
    "catalog_id": re.compile(r"[a-z][a-z0-9._-]{0,63}"),
    "resource_type": re.compile(r"[a-z][a-z0-9_]{0,31}"),
    "resource_id": re.compile(r"[A-Za-z0-9._:-]{1,128}"),
}


def parse_refs(value: object) -> tuple[Ref, ...]:
    """At most three references, each exactly the three parts; ValueError otherwise."""
    if not isinstance(value, list) or len(value) > REFS_MAX:
        raise ValueError("refs")
    out = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != _REF_KEYS:
            raise ValueError("refs")
        for key, pattern in _REF_PART.items():
            part = item[key]
            if not isinstance(part, str) or not pattern.fullmatch(part):
                raise ValueError("refs")
        out.append(Ref(item["catalog_id"], item["resource_type"], item["resource_id"]))
    if len(set(out)) != len(out):
        raise ValueError("refs")
    return tuple(out)


class PrefsSource(Protocol):
    async def prefs(self, person: str) -> Prefs:
        """The person's notification preference; PrefsError or OSError when unreadable."""
        ...


class Addresses(Protocol):
    async def address(self, person: str) -> str | None:
        """The verified mail address of the person at the identity provider, if known."""
        ...


class Mailer(Protocol):
    async def send(self, mail: EmailMessage) -> None:
        """Hand the mail to the relay of the platform, or MailError."""
        ...


class RefCheck(Protocol):
    async def link(self, person: str, ref: Ref) -> str | None:
        """The address of the source when the person may open it now, else None."""
        ...


@dataclass
class MemoryAddresses:
    """Addresses of persons seen with a verified address in this process."""

    known: dict[str, str]

    async def address(self, person: str) -> str | None:
        return self.known.get(person)

    def keep(self, person: str, address: str) -> None:
        self.known[person] = address


@dataclass(frozen=True)
class MailSettings:
    """The sender of the installation and the addresses the mail links to."""

    sender_name: str
    sender_address: str
    chat_url: str
    notifications_url: str


@dataclass(frozen=True)
class Delivery:
    """What delivery needs besides the reminder store and the chat window."""

    prefs: PrefsSource | None = None
    mailer: Mailer | None = None
    addresses: Addresses | None = None
    mail: MailSettings | None = None
    refs: RefCheck | None = None

    @property
    def mail_ready(self) -> bool:
        return self.mailer is not None and self.addresses is not None and self.mail is not None

    async def mail_missing(self, person: str) -> bool:
        """Whether the person chose mail as a channel while no mail exit is set up.

        Delivery then uses the chat window alone (ASS-16-A6); the window tells
        her (ASS-46-A3). An unreadable preference is no choice.
        """
        if self.prefs is None or self.mail_ready:
            return False
        try:
            prefs = await self.prefs.prefs(person)
        except (PrefsError, OSError, ValueError):
            return False
        return MAIL in (prefs.preferred, prefs.fallback)

    async def prefs_of(self, person: str) -> Prefs:
        if self.prefs is None:
            return CHAT_ONLY
        try:
            prefs = await self.prefs.prefs(person)
        except (PrefsError, OSError, ValueError):
            return CHAT_ONLY
        if not self.mail_ready:
            # Mail not set up: it is never a channel (ASS-16-A6).
            return Prefs(CHAT, NONE, prefs.fallback_after, prefs.quiet, prefs.time_zone)
        return prefs


def source_lines(links: list[str | None], lang: str, refs: tuple[Ref, ...] = ()) -> list[str]:
    """One line per reference: its address when it is open to the person, else the notice.

    A run of Flow (ADR 0066) was named to the person by Flow's own signed
    notice; without an address it is named by its number, never "no longer
    accessible": Flow checks her right when she opens it.
    """
    out = [translate(SOURCE_LINE, lang).format(link=link) for link in links if link]
    kinds = [r.catalog_id for r in refs] if len(refs) == len(links) else [""] * len(links)
    named = [
        translate(NAMED_REFS[kind], lang).format(id=ref.resource_id)
        for link, kind, ref in zip(links, kinds, refs or [None] * len(links), strict=True)
        if link is None and kind in NAMED_REFS and ref is not None
    ]
    out += named
    if sum(link is None for link in links) > len(named):
        out.append(translate(UNREACHABLE, lang))
    return out


def _one_line(text: str, limit: int) -> str:
    """A single line for the mail template: no line break, no hidden character."""
    kinds = [unicodedata.category(c) for c in text]
    shown = "".join(" " if k == "Cc" else c for c, k in zip(text, kinds, strict=True) if k != "Cf")
    return " ".join(shown.split())[:limit] or "…"


def compose_mail(  # noqa: PLR0913 - one mail with its parts
    settings: MailSettings,
    to: str,
    *,
    text: str,
    due_at: datetime,
    zone: ZoneInfo,
    late: str,
    lang: str,
    now: datetime,
) -> EmailMessage:
    """The kit's notification mail: text and link only, never a linked source (ASS-17-A4).

    Sender name, subject, first line, link and footer come from the kit's one
    template for every module (ASS-42-A6, KE-25): the installation's name, the
    subject "Erinnerung: <text>", "Aus Assistant", one link into the chat window
    and the reason with the way to the notifications in My area. A text longer
    than the subject takes is given in full as the first sentence.
    """
    line = _one_line(text, MAIL_BODY_CHARS)
    title = line[:SUBJECT_TEXT]
    body = [line] if len(line) > len(title) else []
    body.append(translate(DUE_LINE, lang).format(when=describe(due_at, zone, lang)))
    if late:
        body.append(_one_line(late, MAIL_BODY_CHARS))
    try:
        note = render_notification(
            {
                "lang": lang if lang in MAIL_LANGS else "en",
                "kind": "reminder",
                "title": title,
                "module": MODULE,
                "installation": settings.sender_name,
                "object_url": settings.chat_url,
                "notifications_url": settings.notifications_url,
                "body": body,
            }
        )
    except MailInputError as exc:
        # The settings are checked at start (mail_settings); this is the last guard.
        raise MailError(str(exc)) from None
    mail = EmailMessage()
    mail["From"] = formataddr((note.sender_name, settings.sender_address))
    mail["To"] = to
    mail["Subject"] = note.subject
    mail["Date"] = format_datetime(now.astimezone(UTC))
    mail["Message-ID"] = f"<{uuid.uuid4().hex}@{settings.sender_address.rpartition('@')[2]}>"
    # Marked as written by a machine: no out-of-office answers, no loops (RFC 3834).
    mail["Auto-Submitted"] = "auto-generated"
    mail["X-Auto-Response-Suppress"] = "All"
    mail.set_content(note.text, subtype="plain", charset="utf-8")
    mail.add_alternative(note.html, subtype="html", charset="utf-8")
    return mail


def mail_settings(
    sender_name: str, sender_address: str, chat_url: str, notifications_url: str
) -> MailSettings:
    """Mail settings the kit's template takes, or ValueError naming the setting."""
    settings = MailSettings(sender_name, sender_address, chat_url, notifications_url)
    try:
        render_notification(
            {
                "lang": "en",
                "kind": "reminder",
                "title": "check",
                "module": MODULE,
                "installation": sender_name,
                "object_url": chat_url,
                "notifications_url": notifications_url,
            }
        )
    except MailInputError as exc:
        raise ValueError(str(exc)) from None
    return settings


def plain_text(mail: EmailMessage) -> str:
    """The plain text part of a mail of this module."""
    part = mail.get_body(preferencelist=("plain",))
    return str(part.get_content()) if isinstance(part, EmailMessage) else ""


def late_line(due_at: datetime, zone: ZoneInfo, lang: str, *, caught_up: bool = False) -> str:
    """The sentence of a late delivery; after a restore it says "caught up" instead."""
    local = due_at.astimezone(zone)
    when = (
        f"{local:%d.%m.%Y}, {local:%H:%M} Uhr"
        if lang == "de"
        else f"{local:%Y-%m-%d}, {local:%H:%M}"
    )
    return translate(CAUGHT_UP_LINE if caught_up else LATE_LINE, lang).format(when=when)
