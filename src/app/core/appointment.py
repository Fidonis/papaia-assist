"""Appointment with an external person (FA-22): what a reply may decide.

The reply is foreign content; it reaches this code only as a reader result
of the task `extract_appointment`. It can select one of the offered slots by
exact start; anything else, and more than one match, goes back to the
principal. Attendees and duration come from the case, never from the reply.
"""

from __future__ import annotations

from email.utils import getaddresses
from typing import Any

from app.core.reader import ForeignText, ReaderResult

OFFERED_ONLY = True


class AppointmentError(ValueError):
    code = "ASSIST-APPOINTMENT-ATTENDEE"


def pick_slot(result: ReaderResult, offered: list[dict[str, Any]]) -> dict[str, Any] | None:
    if result.task != "extract_appointment":
        return None
    proposed = result.fields.get("proposed", [])
    starts = {_text(p["start"])[:16] for p in proposed} if isinstance(proposed, list) else set()
    hits = [o for o in offered if str(o["start"])[:16] in starts]
    return hits[0] if len(hits) == 1 else None


def _text(value: object) -> str:
    return value.text if isinstance(value, ForeignText) else str(value)


def booking_params(slot: dict[str, Any], *, external: str, subject: str) -> dict[str, Any]:
    addrs = [a for _, a in getaddresses([external]) if a]
    if len(addrs) != 1 or addrs[0] != external.strip():
        raise AppointmentError("exactly one external attendee from the case")
    return {
        "attendees": [addrs[0]],
        "start": slot["start"],
        "minutes": slot["minutes"],
        "subject": subject,
    }
