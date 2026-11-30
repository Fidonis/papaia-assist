"""Conversation history at the model call (ASS-04, spec F-ASS-03, ADR 0040).

The model of a turn gets the earlier lines of this one conversation of this
one person: what the person wrote and what the assistant answered, oldest
first, at most `history_max_lines` (default 20, 0 to 50), the oldest dropped
first. Tool results are never part of it: a turn passes them to the model
only as the reader's extract (AR-04), and the conversation keeps only the
answer. Lines of a group room never enter a direct conversation, lines of
another person never enter at all, and a deleted line is gone for good,
because the history is read from the same store the person deletes in.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from app.channels.web import WebChat, room_of

DEFAULT_MAX_LINES = 20
MAX_LINES = 50

Role = Literal["user", "assistant"]
_ROLES: dict[str, Role] = {"person": "user", "assistant": "assistant"}


@dataclass(frozen=True)
class HistoryLine:
    role: Role
    text: str


class HistoryPort(Protocol):
    async def before(self, person: str, room: str, message_id: str) -> list[HistoryLine]:
        """The person's lines in `room` before the message `message_id`, oldest first."""
        ...


def max_lines_from(raw: str) -> int:
    """The configured limit (`ASSIST_HISTORY_MAX_LINES`); empty means the default."""
    text = raw.strip()
    if not text:
        return DEFAULT_MAX_LINES
    if not (text.isascii() and text.isdigit()) or not 0 <= int(text) <= MAX_LINES:
        raise ValueError(f"a whole number from 0 to {MAX_LINES} is required")
    return int(text)


def window(lines: Sequence[HistoryLine], max_lines: int) -> tuple[HistoryLine, ...]:
    """The newest `max_lines` lines, still oldest first."""
    if max_lines <= 0:
        return ()
    return tuple(lines[-max_lines:])


class ChatHistory:
    """History from the chat window's conversation (`app.channels.web.WebChat`).

    The window keeps exactly one conversation per person, `web:<person>`; for
    any other room this source has no lines. The person's current message is
    already kept when the core takes the turn: it and anything after it are
    cut off at its key.
    """

    def __init__(self, chat: WebChat) -> None:
        self.chat = chat

    async def before(self, person: str, room: str, message_id: str) -> list[HistoryLine]:
        if not person or room != room_of(person):
            return []
        lines = await self.chat.lines(person)
        cut = next((i for i, ln in enumerate(lines) if ln.key == message_id), len(lines))
        # Notices of workflows were written by code, not said in the conversation.
        return [
            HistoryLine(_ROLES[ln.sender], ln.text) for ln in lines[:cut] if ln.sender in _ROLES
        ]
