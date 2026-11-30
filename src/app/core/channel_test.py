"""Test message of My area for the chat window (F-ASS-15, MF-12; ME-07-A8).

My area asks the assistant to put one card with a fixed sentence into the
person's conversation "Zugestellte Erinnerungen"; it never sends anything
itself. Nothing from the request reaches the card: the sentence is fixed and
names only the installation. The person triggers it herself, so quiet hours
and the preferred channel do not apply, and no mail goes out.

At most `LIMIT` test messages per person within `WINDOW_S` seconds. The count
is taken before the card is posted and kept where assist-api keeps its state
(`app.db.channel_tests` in assist-db), so a restart does not reset it. The
store holds a digest of the person and the time of each accepted call, never
the person; a refused call is not counted.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from app.i18n.catalog import translate

PATH = "/api/v1/channels/chat_window/test"
LIMIT = 3
WINDOW_S = 600
# The operation of the audit row and of the stops.
ACTION = "channel.test"
# A line with this key prefix is a delivery: unread until the window shows it.
KEY_PREFIX = "test:"
# English is the source; German in the catalogue (MF-12).
TEXT = "This is a test message from {name}."
SENT = "ASSIST-TEST-SENT"
LIMITED = "ASSIST-TEST-RATE-LIMITED"
STOPPED = "ASSIST-TEST-STOPPED"
# The request has no body; `{}` is the largest one taken.
BODY_MAX = 16


def mark(person: str) -> str:
    """The digest that counts a person's test messages; it does not name her."""
    return hashlib.sha256(f"channel-test\0{person}".encode()).hexdigest()


def card_text(name: str, lang: str) -> str:
    return translate(TEXT, lang).format(name=name)


def wait_s(stamps: list[datetime], now: datetime) -> int | None:
    """None while fewer than `LIMIT` stamps lie in the window, else whole seconds to wait."""
    window = timedelta(seconds=WINDOW_S)
    recent = sorted(at for at in stamps if now - at < window)
    if len(recent) < LIMIT:
        return None
    left = (recent[-LIMIT] + window - now).total_seconds()
    return max(1, math.ceil(left))


class ChannelTests(Protocol):
    async def take(self, person: str, now: datetime) -> int | None:
        """Count one test message at `now`: None when taken, else the seconds until one is."""
        ...


@dataclass
class MemoryChannelTests:
    """The count in this process, for tests and the stand-in; assist-db keeps it in a run."""

    _stamps: dict[str, list[datetime]] = field(default_factory=dict)

    async def take(self, person: str, now: datetime) -> int | None:
        key = mark(person)
        window = timedelta(seconds=WINDOW_S)
        kept = [at for at in self._stamps.get(key, []) if now - at < window]
        wait = wait_s(kept, now)
        if wait is None:
            kept.append(now)
        self._stamps[key] = kept
        return wait
