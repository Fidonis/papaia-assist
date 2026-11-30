"""Channel of the web workplace: the chat window on the assistant's page (ADR 0020).

The window is a channel provider like a chat bridge (AR-02, AR-08): the
person's message goes to assist-core as a signed conversation event, the core's
answer comes back signed. The channel knows only one conversation per person,
the room `web:<person>`; its trust level is high (SE-07), because the person is
signed in at the platform.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

from app.channels.codec import signed
from app.channels.contract import ContractError

ROOM_PREFIX = "web:"
CHANNEL = "web"
SOURCE = "assist-web"
MAX_TEXT = 4000
# The core's summary for "What did I miss?" waits for the model (ADR 0057).
CATCH_UP_S = 60.0

# A notice is a line that code wrote for the person: neither said by the person
# nor answered by the assistant (ADR 0034). An error line holds the code and the
# correlation id of a message of pattern 8, never its text (ADR 0045). A card
# line holds the card's code, label and content (ADR 0049).
Sender = Literal["person", "assistant", "notice", "error", "card"]


# Lines that deliver something to the person, by the prefix of their key: a
# reminder, a rule on an occasion and its notice, a room reminder's notice, a
# notice of Flow or Studio, a test message of My area (F-ASS-15 no. 3). They
# stay unread until the window has shown them; what she wrote and the answers
# to it are no deliveries.
DELIVERY_PREFIXES = (
    "reminder:",
    "occasion:",
    "occasion-held:",
    "room-notice:",
    "flow:",
    "studio:",
    "test:",
)


def delivery_line(key: str) -> bool:
    return key.startswith(DELIVERY_PREFIXES)


def room_of(person: str) -> str:
    return ROOM_PREFIX + person


def person_of(room: str) -> str:
    """The person of a room of this channel; anything else is no room of it."""
    person = room.removeprefix(ROOM_PREFIX)
    if not room.startswith(ROOM_PREFIX) or not person or "/" in person or ".." in person:
        raise ContractError("ASSIST-CHANNEL-ROOM")
    return person


class NewLines:
    """Wakes the open windows of a person when a line of hers was kept (ASS-42-A2).

    Every line of the window is written by assist-api, so the open streams of
    its process learn of each one here. A stream registers before it reads, so
    a line kept while it reads wakes it again; nothing here waits by itself.
    """

    def __init__(self) -> None:
        self._open: dict[str, set[asyncio.Event]] = {}

    def listen(self, person: str) -> asyncio.Event:
        event = asyncio.Event()
        self._open.setdefault(person, set()).add(event)
        return event

    def unlisten(self, person: str, event: asyncio.Event) -> None:
        events = self._open.get(person)
        if events is not None:
            events.discard(event)
            if not events:
                del self._open[person]

    def wake(self, person: str) -> None:
        # Only the person's own streams: another person's window learns nothing.
        for event in self._open.get(person, ()):
            event.set()


@dataclass(frozen=True)
class ChatLine:
    seq: int
    sender: Sender
    text: str
    at: int
    # Only a notice carries one: an address that was checked before it was kept.
    link: str = ""
    # Key of the delivery: the message id of the event the person's line became.
    key: str = ""


class WebChat(Protocol):
    # The open windows of each person, woken by every line kept for her (ASS-42-A2).
    new_lines: NewLines

    async def add(self, person: str, sender: Sender, text: str, key: str) -> ChatLine | None: ...

    async def lines(self, person: str, *, after: int = 0) -> list[ChatLine]: ...

    async def notice(  # noqa: PLR0913 - one notice with its parts
        self,
        person: str,
        title: str,
        link: str,
        delivery: str,
        facts: dict[str, str],
        *,
        origin: str = "flow",
    ) -> ChatLine | None:
        """Keep a notice of another module once per delivery of that module; None for a repeat.

        `origin` names the sending module (`flow`, `studio`); the line's key is
        `<origin>:<delivery>`, so the same id of two modules never collides.
        """
        ...

    async def clear(self, person: str) -> None:
        """Delete every line of the person's conversation (ASS-04-A4)."""
        ...

    async def set_waiting(self, person: str, *, on: bool) -> None: ...

    async def waiting(self, person: str) -> bool: ...

    async def unread(self, person: str) -> list[int]:
        """The numbers of her delivery lines the window has not shown yet (ASS-42-A1)."""
        ...

    async def mark_read(self, person: str, upto: int) -> None:
        """Her lines up to `upto` are shown."""
        ...


@dataclass
class MemoryWebChat:
    """For tests and the stand-in; `app.db.web_chat.DbWebChat` keeps it in assist-db."""

    _lines: dict[str, list[ChatLine]] = field(default_factory=dict)
    _keys: set[str] = field(default_factory=set)
    _waiting: set[str] = field(default_factory=set)
    _deliveries: set[str] = field(default_factory=set)
    _read: dict[str, int] = field(default_factory=dict)
    _seq: int = 0
    new_lines: NewLines = field(default_factory=NewLines)

    async def add(self, person: str, sender: Sender, text: str, key: str) -> ChatLine | None:
        if key in self._keys:
            return None  # a repeat of a delivered answer (NF-09)
        self._keys.add(key)
        self._seq += 1
        line = ChatLine(self._seq, sender, text, int(time.time()), key=key)
        self._lines.setdefault(person, []).append(line)
        self.new_lines.wake(person)
        return line

    async def lines(self, person: str, *, after: int = 0) -> list[ChatLine]:
        return [ln for ln in self._lines.get(person, []) if ln.seq > after]

    async def notice(  # noqa: PLR0913 - one notice with its parts
        self,
        person: str,
        title: str,
        link: str,
        delivery: str,
        facts: dict[str, str],
        *,
        origin: str = "flow",
    ) -> ChatLine | None:
        del facts  # the journal of this process is the caller's
        key = f"{origin}:{delivery}"
        if key in self._deliveries:
            return None
        self._deliveries.add(key)
        self._seq += 1
        line = ChatLine(self._seq, "notice", title, int(time.time()), link, key)
        self._lines.setdefault(person, []).append(line)
        self.new_lines.wake(person)
        return line

    async def clear(self, person: str) -> None:
        self._lines.pop(person, None)
        self._waiting.discard(person)

    async def set_waiting(self, person: str, *, on: bool) -> None:
        if on:
            self._waiting.add(person)
        else:
            self._waiting.discard(person)

    async def waiting(self, person: str) -> bool:
        return person in self._waiting

    async def unread(self, person: str) -> list[int]:
        read = self._read.get(person, 0)
        return [
            ln.seq for ln in self._lines.get(person, []) if ln.seq > read and delivery_line(ln.key)
        ]

    async def mark_read(self, person: str, upto: int) -> None:
        self._read[person] = max(self._read.get(person, 0), upto)


class CoreInlet(Protocol):
    async def deliver(self, event: dict[str, Any]) -> bool: ...


class HttpCoreInlet:
    """Hands an event to assist-core's inlet, signed as `assist-web`."""

    def __init__(self, http: httpx.AsyncClient, *, secret: str) -> None:
        self.http, self.secret = http, secret

    async def deliver(self, event: dict[str, Any]) -> bool:
        body, headers = signed(event, self.secret, now=int(time.time()))
        try:
            r = await self.http.post("/inlet", content=body, headers=headers)
        except httpx.HTTPError:
            return False
        return r.status_code == httpx.codes.ACCEPTED

    async def catch_up(self, lines: list[dict[str, str]], lang: str) -> object:
        """The core's summary of the lines for "What did I miss?" (ADR 0057).

        Signed like an event; answered at once and kept by neither side. Any
        failure is `ASSIST-ROOM-CATCHUP-DOWN`: the page says the model is not there.
        """
        from app.core.catch_up import EVENT_TYPE  # noqa: PLC0415
        from app.core.group_rooms import CatchUpError  # noqa: PLC0415

        ce = {
            "specversion": "1.0",
            "id": f"catch-up:{uuid.uuid4().hex}",
            "source": SOURCE,
            "type": EVENT_TYPE,
            "data": {"lang": lang, "lines": lines},
        }
        body, headers = signed(ce, self.secret, now=int(time.time()))
        try:
            r = await self.http.post(
                "/room/catch-up", content=body, headers=headers, timeout=CATCH_UP_S
            )
            out = r.json() if r.status_code == httpx.codes.OK else None
        except (httpx.HTTPError, ValueError):
            out = None
        if not isinstance(out, dict):
            raise CatchUpError("ASSIST-ROOM-CATCHUP-DOWN")
        return out
