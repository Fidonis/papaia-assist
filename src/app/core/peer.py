"""What an assistant tells another assistant (FA-77 "disclosure to other assistants").

A request from another assistant is foreign content. The answer is built from
calendar facts by code, never by the model, and holds exactly the fields the
principal's setting allows, whatever the request asks for.
"""

from __future__ import annotations

from dataclasses import dataclass

FIELDS_BY_SETTING = {
    "none": frozenset(),
    "free_busy": frozenset({"start", "end", "busy"}),
    "details": frozenset({"start", "end", "busy", "title"}),
}


@dataclass(frozen=True)
class Slot:
    start: str
    end: str
    busy: bool
    title: str
    location: str
    attendees: tuple[str, ...]


def answer_peer(slots: list[Slot], *, setting: str) -> list[dict[str, object]]:
    allowed = FIELDS_BY_SETTING[setting]
    if not allowed:
        return []
    return [{k: getattr(s, k) for k in sorted(allowed)} for s in slots]
