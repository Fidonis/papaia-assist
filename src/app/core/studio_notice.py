"""Notices of papaia Studio for a person: what is taken and what is shown (ADR 0069).

Studio reads the person's notification preference itself (`svc-studio-notify`,
F-ASS-15 Nr. 3, modul-studio S-14 Nr. 5/6). When the chat window is the channel,
it hands the notice over as one signed CloudEvents envelope with pointer
content: person, kind, title and a link into its console. It is built like a
notice of Flow (ADR 0034) and checked the same way, with its own key; unlike
Flow's open contract, this one is closed: a field that is not part of it
refuses the whole envelope.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.core.audience import AudienceDecision, Profile, Source, source_allowed
from app.core.content import Content, DataClass, Origin
from app.core.flow_notice import BODY_MAX, ID_MAX, TITLE_MAX, console_link, one_line
from app.core.persons import person_id

PATH = "/hooks/studio"
EVENT_TYPE = "studio.notification"
ACTION = "studio.notice"
ORIGIN = "studio"
# The service account of Studio in the audit row (RE-74).
SENDER = "papaia-studio"
# Occasions of S-14 Nr. 5 and 6: the result of a review, an app shared with the person.
KINDS = ("review_result", "app_shared")

__all__ = [
    "ACTION",
    "BODY_MAX",
    "EVENT_TYPE",
    "KINDS",
    "ORIGIN",
    "PATH",
    "SENDER",
    "TITLE_MAX",
    "StudioNotice",
    "may_show",
    "parse",
]

_ENVELOPE = frozenset({"specversion", "id", "source", "type", "time", "datacontenttype", "data"})
_ENVELOPE_NEEDED = frozenset({"specversion", "id", "type", "data"})
_DATA = frozenset({"person", "kind", "title", "link"})
_DATA_NEEDED = frozenset({"person", "kind", "title"})
_TEXT_MAX = 500
_ID = re.compile(rf"^[\x21-\x7e]{{1,{ID_MAX}}}$")


class StudioNoticeError(ValueError):
    def __init__(self, code: str = "ASSIST-NOTICE-ENVELOPE") -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class StudioNotice:
    delivery: str
    person: str
    kind: str
    title: str
    link: str

    def content(self) -> Content:
        """The title as what it is: foreign text of a class nobody stated (AR-03)."""
        return Content(
            self.title,
            trusted=False,
            data_class=DataClass.parse(None),
            origin=Origin(ORIGIN, self.delivery),
        )

    def facts(self) -> dict[str, str]:
        """What the governance chain holds: identifiers, never the title (SE-52)."""
        return {
            "delivery": self.delivery,
            "kind": self.kind,
            "link": "shown" if self.link else "omitted",
        }


def _closed(value: Any, allowed: frozenset[str], needed: frozenset[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or not needed <= set(value) <= allowed:
        raise StudioNoticeError
    return value


def _text(value: Any, *, optional: bool = False) -> str:
    if optional and value is None:
        return ""
    # The size of the whole body is bounded before it is read (BODY_MAX).
    if not isinstance(value, str):
        raise StudioNoticeError
    return value


def parse(envelope: Any, *, console: str) -> StudioNotice:
    """The notice of an envelope, or `StudioNoticeError` when it is none.

    Every field is checked; a field outside the contract, a kind outside the
    fixed list or a title that is empty after cleaning refuses the envelope.
    A person that is no id of the identity provider becomes empty and is
    refused by the caller.
    """
    env = _closed(envelope, _ENVELOPE, _ENVELOPE_NEEDED)
    if env["specversion"] != "1.0" or env["type"] != EVENT_TYPE:
        raise StudioNoticeError
    for key in ("source", "time", "datacontenttype"):
        if key in env and (not isinstance(env[key], str) or len(env[key]) > _TEXT_MAX):
            raise StudioNoticeError
    delivery = env["id"]
    if not isinstance(delivery, str) or not _ID.match(delivery):
        raise StudioNoticeError
    data = _closed(env["data"], _DATA, _DATA_NEEDED)
    kind, person = data["kind"], _text(data["person"])
    if kind not in KINDS:
        raise StudioNoticeError
    title = one_line(_text(data["title"]))
    if not title:
        raise StudioNoticeError
    return StudioNotice(
        delivery=delivery,
        person=person_id(person),
        kind=kind,
        title=title,
        link=console_link(_text(data.get("link"), optional=True), console),
    )


def may_show(profile: Profile, notice: StudioNotice) -> AudienceDecision:
    """The audience rule for a notice: a room that holds its person alone."""
    source = Source(ORIGIN, frozenset(), frozenset(), notice.content().data_class)
    decision = source_allowed(profile, source)
    if decision.allowed and profile.member_ids != frozenset({notice.person}):
        return AudienceDecision(False, "audience")
    return decision
