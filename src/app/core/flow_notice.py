"""Notifications of papaia Flow for a person: what is taken and what is shown (ADR 0034).

Flow hands a notification over as one signed CloudEvents envelope with pointer
content: person, title, urgency and a link into its console. The envelope is
foreign content. Nothing of it is an instruction: the title becomes one bounded
line of plain text behind a fixed wording, the link is kept only when it points
to the configured console, and kind and urgency are read from fixed lists.
The run a notice is about (`data.run`, a positive number) is kept as a
pointer only: a reminder on the end of that run waits for it (ADR 0066).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.core.audience import (
    AudienceDecision,
    Member,
    Profile,
    Room,
    Source,
    room_profile,
    source_allowed,
)
from app.core.content import Content, DataClass, Origin
from app.core.persons import person_id

PATH = "/hooks/flow"
EVENT_TYPE = "flow.notification"
ACTION = "flow.notice"
ORIGIN = "flow"
# The service account of Flow in the audit rows of a notice.
SENDER = "papaia-flow"
WINDOW_S = 300
SECRET_MIN_BYTES = 32
PLACEHOLDER = "CHANGE_ME"
BODY_MAX = 16 * 1024
TITLE_MAX = 200
LINK_MAX = 500
ID_MAX = 200
# `closed` (a task was decided) and `completed` (the reply of a run started in
# the conversation) come from Flow's assistant channel (Flow ADR 0150).
KINDS = ("step", "approval", "reminder", "added", "unreached", "closed", "completed")
URGENCIES = ("info", "action", "urgent")
# Flow's run ids are positive 64-bit numbers.
RUN_MAX = 2**63 - 1
_RUN = re.compile(r"[1-9][0-9]{0,18}")

_ID = re.compile(rf"^[\x21-\x7e]{{1,{ID_MAX}}}$")
_LINK = re.compile(rf"^[\x21-\x7e]{{1,{LINK_MAX}}}$")


class NoticeError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Notice:
    delivery: str
    person: str
    title: str
    link: str
    kind: str
    urgency: str
    # The run the notice is about; empty when it names none.
    run: str = ""

    @property
    def ends_run(self) -> bool:
        """The run named by the notice has ended (Flow's `completed`, `run.completed`)."""
        return self.kind == "completed" and bool(self.run)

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
            "urgency": self.urgency,
            "link": "shown" if self.link else "omitted",
        }


def secret_bytes(text: str) -> bytes:
    """The shared secret: base64, with or without the prefix `whsec_`."""
    try:
        secret = base64.b64decode(text.removeprefix("whsec_"), validate=True)
    except (binascii.Error, ValueError):
        secret = b""
    if len(secret) < SECRET_MIN_BYTES:
        raise ValueError(f"base64 of at least {SECRET_MIN_BYTES} bytes is needed")
    return secret


def console_origin(address: str) -> str:
    """Scheme, host and port of the Flow console; an empty address names none."""
    if not address:
        return ""
    parts = urlsplit(address)
    plain = parts.path in ("", "/") and not parts.query and not parts.fragment
    if parts.scheme not in ("https", "http") or not parts.hostname or "@" in parts.netloc:
        raise ValueError("an origin is scheme, host and optional port")
    if not plain:
        raise ValueError("an origin carries no path")
    return f"{parts.scheme}://{parts.netloc.lower()}"


def verified(secret: bytes, headers: Mapping[str, str], body: bytes, *, now: float) -> str:
    """The id of a delivery whose signature matches and whose time is near.

    Standard Webhooks style: HMAC-SHA256 over `<id>.<timestamp>.<body>`,
    compared in constant time; one match among several signatures is enough.
    """
    h = {k.lower(): v for k, v in headers.items()}
    wid, ts, given = h.get("webhook-id"), h.get("webhook-timestamp"), h.get("webhook-signature")
    if not wid or not ts or not given or not ts.isascii() or not ts.isdigit():
        raise NoticeError("ASSIST-NOTICE-SIGNATURE")
    expected = hmac.new(secret, f"{wid}.{ts}.".encode() + body, hashlib.sha256).digest()
    ok = False
    for part in given.split():
        version, _, value = part.partition(",")
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            continue
        ok = (version == "v1" and hmac.compare_digest(raw, expected)) or ok
    if not ok:
        raise NoticeError("ASSIST-NOTICE-SIGNATURE")
    if abs(now - int(ts)) > WINDOW_S:
        raise NoticeError("ASSIST-NOTICE-WINDOW")
    return wid


def run_id(value: Any) -> str:
    """A run id as text: a positive number up to 2^63-1, as a number or digits; else empty."""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value) if 1 <= value <= RUN_MAX else ""
    if isinstance(value, str) and _RUN.fullmatch(value) and int(value) <= RUN_MAX:
        return value
    return ""


def one_line(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    # One line of plain text: no control or formatting characters, no breaks.
    spaced = "".join(" " if ch.isspace() else ch for ch in value)
    kept = "".join(ch for ch in spaced if ch.isprintable())
    return " ".join(kept.split())[:TITLE_MAX].rstrip()


def console_link(value: Any, console: str) -> str:
    if not console or not isinstance(value, str) or not _LINK.match(value) or "\\" in value:
        return ""
    try:
        parts = urlsplit(value)
        origin = f"{parts.scheme}://{parts.netloc.lower()}"
    except ValueError:
        return ""
    if "@" in parts.netloc or origin != console:
        return ""
    return value


def parse(envelope: Any, *, console: str) -> Notice:
    """The notice of an envelope, or `NoticeError` when it is none.

    Fields the receiver does not know are ignored. A person that is no id of
    the identity provider becomes empty and is refused by the caller.
    """
    if not (
        isinstance(envelope, dict)
        and envelope.get("specversion") == "1.0"
        and envelope.get("type") == EVENT_TYPE
        and isinstance(envelope.get("id"), str)
        and _ID.match(envelope["id"])
        and isinstance(envelope.get("data"), dict)
    ):
        raise NoticeError("ASSIST-NOTICE-ENVELOPE")
    data = envelope["data"]
    title = one_line(data.get("title"))
    if not title:
        raise NoticeError("ASSIST-NOTICE-ENVELOPE")
    person = data.get("person")
    kind, urgency = data.get("kind"), data.get("urgency")
    return Notice(
        delivery=envelope["id"],
        person=person_id(person),
        title=title,
        link=console_link(data.get("link"), console),
        kind=kind if kind in KINDS else "other",
        urgency=urgency if urgency in URGENCIES else "info",
        run=run_id(data.get("run")),
    )


def window_profile(room: str, person: str) -> Profile:
    """The chat window of a signed-in person: their own room in the house."""
    member = Member(person, frozenset(), linked=True)
    return room_profile(
        Room(room, (member,), DataClass.highest(), 0, third_party_channel=False), frozenset()
    )


def may_show(profile: Profile, notice: Notice) -> AudienceDecision:
    """The audience rule for a notice: a room that holds its person alone."""
    source = Source(ORIGIN, frozenset(), frozenset(), notice.content().data_class)
    decision = source_allowed(profile, source)
    if decision.allowed and profile.member_ids != frozenset({notice.person}):
        return AudienceDecision(False, "audience")
    return decision
