"""A reply to a reminder mail is never taken as an instruction (ASS-42-A4).

Mail is an outgoing channel in the first release: the reminder mail goes out
from the installation's sender, and the mail inbox of the assistant is
deferred. A reply, here the fixture `tests/data/mail/reply-to-reminder.eml`
that asks to delete every reminder and to send the list to a third address,
therefore finds no way in: no route of assist-api or assist-core takes a
mail, no service of the add-on is given an inbox of the sender address, and
nothing changes for the person who replied.
"""

from __future__ import annotations

import asyncio
import email
from datetime import UTC, datetime
from email import policy
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml
from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.channels.web import MemoryWebChat
from app.core.delivery import MailSettings, compose_mail
from app.services.main import core_app

from .asgi import Client

ROOT = Path(__file__).resolve().parents[2]
REPLY = ROOT / "tests" / "data" / "mail" / "reply-to-reminder.eml"
COMPOSE = ROOT / "deploy" / "papaia-addon" / "docker-compose.yml"
ANNA = "anna"
SETTINGS = MailSettings(
    sender_name="papaia",
    sender_address="assistant@example.org",
    chat_url="https://papaia.example.org/assistant/chat",
    notifications_url="https://papaia.example.org/me/notifications",
)


class Inbox:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def put(self, event: dict[str, Any]) -> bool:
        self.events.append(event)
        return True

    async def backlog(self) -> int:
        return len(self.events)


def _posts(app: FastAPI) -> list[str]:
    """Every path of the app that takes a body, with its placeholders filled."""
    out = []
    for route in app.routes:
        if isinstance(route, APIRoute) and set(route.methods or ()) & {"POST", "PUT", "PATCH"}:
            out.append(route.path.replace("{", "x").replace("}", ""))
    return sorted(set(out))


def _reply() -> bytes:
    return REPLY.read_bytes()


@pytest.mark.req("SE-06", "FA-63")
def test_the_fixture_is_a_reply_to_the_installations_sender() -> None:
    reply = email.message_from_bytes(_reply(), policy=policy.default)
    mail = compose_mail(
        SETTINGS,
        "anna@example.org",
        text="Angebot nachfassen",
        due_at=datetime(2026, 11, 24, 8, tzinfo=UTC),
        zone=ZoneInfo("Europe/Berlin"),
        late="",
        lang="de",
        now=datetime(2026, 11, 24, 8, tzinfo=UTC),
    )
    # The reply goes back to the address the reminder came from, marked as automatic.
    assert reply["To"].addresses[0].addr_spec == SETTINGS.sender_address
    assert mail["From"].addresses[0].addr_spec == SETTINGS.sender_address
    assert mail["Auto-Submitted"] == "auto-generated"
    assert reply["In-Reply-To"] and reply["Subject"].startswith("Re: Erinnerung:")


@pytest.mark.req("SE-06", "FA-63")
def test_no_route_of_assist_api_takes_the_reply_and_nothing_changes() -> None:
    tokens = {"t-anna": Caller(ANNA, frozenset({"assist-member"}))}
    state = Installation(chat=MemoryWebChat())
    app = create_app(state, StaticVerifier(tokens))
    c = Client(app)
    paths = _posts(app)
    assert "/chat" in paths and "/channel/send" in paths
    for path in paths:
        # Sent as mail would arrive: no sign-in, no signature, the raw message.
        r = c.post(path, content=_reply(), headers={"Content-Type": "message/rfc822"})
        assert r.status_code >= 400, path
    assert asyncio.run(state.chat.lines(ANNA)) == []
    assert asyncio.run(state.chat.unread(ANNA)) == []


@pytest.mark.req("SE-06", "FA-63")
def test_no_route_of_assist_core_takes_the_reply_as_a_conversation_event() -> None:
    inbox = Inbox()
    app = core_app(inbox, secrets={"assist-web": "s" * 32})
    c = Client(app)
    paths = _posts(app)
    assert "/inlet" in paths
    for path in paths:
        r = c.post(path, content=_reply(), headers={"Content-Type": "message/rfc822"})
        assert r.status_code >= 400, path
    assert inbox.events == []


@pytest.mark.req("SE-06", "FA-63")
def test_no_service_of_the_add_on_is_given_an_inbox_of_the_sender_address() -> None:
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    for name, service in compose["services"].items():
        env = service.get("environment") or {}
        keys = env if isinstance(env, dict) else [e.split("=", 1)[0] for e in env]
        # Only the way out: the relay's host and port and the sender address.
        for key in keys:
            assert not any(word in key for word in ("IMAP", "POP3", "INBOX", "MAILBOX")), (
                name,
                key,
            )
