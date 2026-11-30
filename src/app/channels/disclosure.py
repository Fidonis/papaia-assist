"""AI disclosure (FA-05, DS-01, DS-02): not switchable.

The display name in every channel carries the marking, the first message in
each room says what the assistant is, and every mail to an external address
carries a notice and the machine-readable header. Drafts that a person checks
and sends stay without it (DS-02).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import getaddresses

from app.channels.intro import introduction
from app.i18n.catalog import translate

CHANNELS = ("web", "mail", "teams", "zulip", "rocketchat", "matrix", "talk")
_SUFFIX = {"de": "(KI)", "en": "(AI)"}
_MARKED = re.compile(r"\S.*\s(?:" + "|".join(re.escape(s) for s in _SUFFIX.values()) + ")$")


class DisclosureError(ValueError):
    code = "ASSIST-DISCLOSURE"


def display_name(name: str, lang: str, *, channel: str) -> str:
    if channel not in CHANNELS:
        raise DisclosureError(f"unknown channel {channel}")
    return f"{name.strip()} {_SUFFIX['de' if lang == 'de' else 'en']}"


def check_display_name(name: str) -> None:
    if not _MARKED.fullmatch(name.strip()):
        raise DisclosureError("the display name must carry the marking")


@dataclass
class RoomDisclosure:
    _told: set[str] = field(default_factory=set)

    def prefix(self, room: str, name: str, lang: str) -> str:
        if room in self._told:
            return ""
        self._told.add(room)
        return introduction(name, lang, reads="addressed")


def mark_external_mail(
    msg: EmailMessage,
    *,
    assistant: str,
    lang: str,
    internal_domains: frozenset[str],
    sent_by_person: bool = False,
) -> EmailMessage:
    if sent_by_person:
        return msg
    rcpts = [a.lower() for _, a in getaddresses(msg.get_all("To", []) + msg.get_all("Cc", []))]
    external = any(a.rpartition("@")[2] not in internal_domains for a in rcpts)
    msg["X-AI-Generated"] = "assistant"
    if external:
        note = translate("This message was written by {name}, an AI assistant.", lang)
        body = msg.get_content().rstrip("\n")
        msg.set_content(f"{body}\n\n-- \n{note.format(name=assistant)}\n")
    return msg
