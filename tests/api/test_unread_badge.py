"""Unread deliveries: the count in the navigation and the mark in the window (F-ASS-15 no. 3).

ASS-42-A1: Anna is signed out; a reminder and a notice of Flow are delivered.
She signs in: both stand as unread at the top of the chat window, and the
navigation of the kit's frame shows the number of unread deliveries. What
she wrote and what the assistant answered her are no deliveries.
"""

from __future__ import annotations

import asyncio
import re

import pytest
from standins import flow_notify

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.channels.web import MemoryWebChat, delivery_line
from app.core.flow_notice import PATH

from .asgi import Client

NOTICE_SECRET = b"s" * 32
ANNA_ID = "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"
BEN_ID = "0b9d6c1e-52aa-4c59-8f0e-2f6a9d3c1e77"
TOKENS = {
    "t-anna": Caller(ANNA_ID, frozenset({"assist-member"})),
    "t-ben": Caller(BEN_ID, frozenset({"assist-member"})),
}
REMINDER_KEY = "reminder:" + "a" * 32 + ":2026-11-20T08:00:00Z:1"


def client() -> tuple[Client, Installation]:
    s = Installation(
        chat=MemoryWebChat(),
        flow_notice_secret=NOTICE_SECRET,
        flow_console=flow_notify.CONSOLE,
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s


def as_(who: str, lang: str = "de") -> dict[str, str]:
    return {"Authorization": f"Bearer t-{who}", "Cookie": "assist_csrf=c1", "Accept-Language": lang}


def nav_row(html: str, href: str) -> str:
    """The label of the navigation row that leads to `href`, as the frame shows it."""
    nav = html[html.index('data-pk-zone="nav"') :]
    # Every row starts with its symbol (kit 0.4.0), the label follows it.
    found = re.search(
        rf'<a href="{re.escape(href)}"[^>]*>\s*(?:<svg\b.*?</svg>\s*)?'
        r'<span class="pk-label">([^<]*)',
        nav,
        flags=re.S,
    )
    assert found is not None, href
    return found.group(1).strip()


def deliver_both(c: Client, s: Installation) -> None:
    """A reminder and a notice of Flow while Anna is away."""
    asyncio.run(s.chat.add(ANNA_ID, "assistant", "Erinnerung: Angebot nachfassen", REMINDER_KEY))
    body, headers = flow_notify.signed(
        flow_notify.event(1, ANNA_ID, "Ablauf offer abgeschlossen", kind="completed"),
        NOTICE_SECRET,
    )
    assert c.post(PATH, content=body, headers=headers).status_code == 200


@pytest.mark.req("FA-63")
def test_the_navigation_shows_the_number_of_unread_deliveries_after_sign_in() -> None:
    c, s = client()
    deliver_both(c, s)
    page = c.get("/settings", headers=as_("anna"))
    assert page.status_code == 200
    assert nav_row(page.text, "/chat") == "Gespräch (2 ungelesen)"
    assert nav_row(c.get("/settings", headers=as_("anna", "en")).text, "/chat") == (
        "Conversation (2 unread)"
    )
    # Ben has nothing delivered: his row carries no count.
    assert nav_row(c.get("/settings", headers=as_("ben")).text, "/chat") == "Gespräch"


@pytest.mark.req("FA-63")
def test_both_stand_as_unread_at_the_top_of_the_window_and_are_read_once_shown() -> None:
    c, s = client()
    deliver_both(c, s)
    page = c.get("/chat", headers=as_("anna")).text
    lines = page[page.index('id="lines"') :]
    # At the top of the window: the count, leading to the first unread delivery.
    top = lines.index("as-unread-count")
    assert top < lines.index("Angebot nachfassen")
    assert "2 ungelesene Zustellungen" in lines and 'href="#as-unread"' in lines
    assert lines.index('id="as-unread"') < lines.index("Angebot nachfassen")
    assert lines.count("data-as-unread") == 2
    # Shown once, they are read: the next page counts none.
    again = c.get("/settings", headers=as_("anna")).text
    assert nav_row(again, "/chat") == "Gespräch"
    assert "as-unread-count" not in c.get("/chat", headers=as_("anna")).text


@pytest.mark.req("FA-63")
def test_her_own_messages_and_the_answers_are_no_unread_deliveries() -> None:
    c, s = client()
    asyncio.run(s.chat.add(ANNA_ID, "person", "Hallo", "k1"))
    asyncio.run(s.chat.add(ANNA_ID, "assistant", "Guten Tag", "k2"))
    assert nav_row(c.get("/settings", headers=as_("anna")).text, "/chat") == "Gespräch"
    asyncio.run(s.chat.add(ANNA_ID, "assistant", "Erinnerung: x", REMINDER_KEY))
    assert nav_row(c.get("/settings", headers=as_("anna")).text, "/chat") == (
        "Gespräch (1 ungelesen)"
    )


@pytest.mark.req("FA-63")
@pytest.mark.parametrize(
    ("key", "counts"),
    [
        (REMINDER_KEY, True),
        ("occasion:" + "a" * 32 + ":4711", True),
        ("occasion-held:" + "a" * 32 + ":2", True),
        ("room-notice:" + "a" * 32 + ":anna", True),
        ("flow:flow-notification-1", True),
        ("studio:studio-notice-1", True),
        ("0f" * 16, False),
    ],
)
def test_which_lines_are_deliveries(key: str, counts: bool) -> None:
    assert delivery_line(key) is counts


@pytest.mark.req("FA-63")
def test_the_store_counts_and_marks_only_the_persons_own_lines() -> None:
    chat = MemoryWebChat()
    asyncio.run(chat.add("anna", "assistant", "Erinnerung: x", REMINDER_KEY))
    asyncio.run(chat.add("ben", "assistant", "Erinnerung: y", "occasion:" + "b" * 32 + ":1"))
    [anna] = asyncio.run(chat.unread("anna"))
    assert asyncio.run(chat.unread("ben")) != []
    asyncio.run(chat.mark_read("anna", anna))
    assert asyncio.run(chat.unread("anna")) == []
    assert len(asyncio.run(chat.unread("ben"))) == 1
