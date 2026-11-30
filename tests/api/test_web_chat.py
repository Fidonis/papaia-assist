"""The chat window of the web workplace (ADR 0020; channel table: Web-Arbeitsplatz).

The page is a channel like any other: the person's message goes to assist-core
as a signed conversation event, the answer comes back signed over the same
contract the chat bridges use (AR-02, AR-08). Only a single conversation with
the signed-in person exists; nothing of it is shown to anybody else.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.channels.codec import encode_send, encode_typing_off, signed
from app.channels.web import MemoryWebChat

from .asgi import Client

STATIC = Path(__file__).resolve().parents[2] / "src" / "app" / "static"

SECRET = "whsec_" + "QkJC" * 8
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"})),
    "t-ben": Caller("ben", frozenset({"assist-member"})),
}


class Core:
    def __init__(self, *, up: bool = True) -> None:
        self.events: list[dict[str, Any]] = []
        self.up = up

    async def deliver(self, event: dict[str, Any]) -> bool:
        if self.up:
            self.events.append(event)
        return self.up


def client(core: Core | None = None) -> tuple[Client, Installation, Core]:
    core = core or Core()
    s = Installation(chat=MemoryWebChat(), core=core, channel_secret=SECRET)
    return Client(create_app(s, StaticVerifier(TOKENS))), s, core


def as_(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer t-{who}", "Cookie": "assist_csrf=c1"}


def answer(c: Client, room: str, text: str, key: str, *, secret: str = SECRET) -> int:
    body, headers = signed(
        encode_send(room, text, key, source="assist-core"), secret, now=int(time.time())
    )
    return c.post("/channel/send", content=body, headers=headers).status_code


@pytest.mark.req("AR-02", "SE-07")
def test_a_message_goes_to_the_core_as_a_direct_conversation_of_the_person() -> None:
    c, s, core = client()
    r = c.post(
        "/chat",
        headers={**as_("anna"), "X-Assist-Fragment": "lines"},
        data={"csrf": "c1", "text": "Was steht an?"},
    )
    assert r.status_code == 200
    [event] = core.events
    data = event["data"]
    assert event["source"] == "assist-web"
    assert data["instance"] == "web" and data["room"] == "web:anna"
    assert data["sender_id"] == "anna" and data["direct"] is True
    assert data["members"] == ["anna", s.assistant_account]
    assert "Was steht an?" in r.text


@pytest.mark.req("SE-06", "SE-10")
def test_the_event_names_the_signed_in_person_and_her_roles_from_the_token() -> None:
    # One core serves every person: it learns who wrote only from the signed event.
    c, _, core = client()
    for who in ("anna", "ben"):
        c.post("/chat", headers=as_(who), data={"csrf": "c1", "text": "Hallo"})
    anna, ben = (e["data"] for e in core.events)
    assert anna["person"] == {"id": "anna", "roles": ["assist-member"]}
    assert ben["person"] == {"id": "ben", "roles": ["assist-member"]}
    assert anna["sender_id"] == "anna" and ben["sender_id"] == "ben"


@pytest.mark.req("SE-56")
def test_without_the_form_token_nothing_is_sent() -> None:
    c, _, core = client()
    r = c.post("/chat", headers=as_("anna"), data={"text": "Hallo"})
    assert r.status_code == 403 and core.events == []


@pytest.mark.req("AR-02")
@pytest.mark.parametrize("text", ["", "   ", "x" * 4001])
def test_empty_or_overlong_messages_are_refused(text: str) -> None:
    c, _, core = client()
    r = c.post("/chat", headers=as_("anna"), data={"csrf": "c1", "text": text})
    assert r.status_code == 422 and core.events == []


@pytest.mark.req("AR-08", "SE-10")
def test_the_answer_reaches_only_the_person_of_the_conversation() -> None:
    c, _, _ = client()
    c.post("/chat", headers=as_("anna"), data={"csrf": "c1", "text": "Hallo"})
    assert answer(c, "web:anna", "Guten Morgen, Anna.", "k1") == 200
    assert "Guten Morgen, Anna." in c.get("/chat/lines", headers=as_("anna")).text
    assert "Guten Morgen" not in c.get("/chat/lines", headers=as_("ben")).text


@pytest.mark.req("AR-08")
def test_an_unsigned_or_foreign_answer_is_refused() -> None:
    c, _, _ = client()
    assert answer(c, "web:anna", "Hallo", "k1", secret="whsec_" + "QUFB" * 8) == 401
    assert c.post("/channel/send", content=b"{}").status_code == 401
    assert "Hallo" not in c.get("/chat/lines", headers=as_("anna")).text


@pytest.mark.req("AR-08")
@pytest.mark.parametrize("room", ["!matrix:example", "web:", "web:anna/../ben"])
def test_an_answer_for_another_kind_of_room_is_refused(room: str) -> None:
    c, _, _ = client()
    assert answer(c, room, "Hallo", "k1") == 422


@pytest.mark.req("NF-09")
def test_a_repeated_answer_appears_once() -> None:
    c, _, _ = client()
    assert answer(c, "web:anna", "Einmal.", "k1") == 200
    assert answer(c, "web:anna", "Einmal.", "k1") == 200
    assert c.get("/chat/lines", headers=as_("anna")).text.count("Einmal.") == 1


@pytest.mark.req("FA-05")
def test_the_assistant_is_marked_as_ai_in_the_window() -> None:
    c, _, _ = client()
    answer(c, "web:anna", "Hallo.", "k1")
    page = c.get("/chat", headers={**as_("anna"), "Accept-Language": "de"}).text
    assert "Fido" in page and "KI" in page


@pytest.mark.req("FA-03")
def test_the_window_shows_that_the_assistant_works_until_the_answer_or_typing_off() -> None:
    c, _, _ = client()
    c.post("/chat", headers=as_("anna"), data={"csrf": "c1", "text": "Hallo"})
    assert "data-waiting" in c.get("/chat/lines", headers=as_("anna")).text
    body, headers = signed(
        encode_typing_off("web:anna", "off-1", source="assist-core"), SECRET, now=int(time.time())
    )
    assert c.post("/channel/typing", content=body, headers=headers).status_code == 200
    assert "data-waiting" not in c.get("/chat/lines", headers=as_("anna")).text


@pytest.mark.req("NF-06")
def test_when_the_core_is_down_the_person_is_told_and_nothing_waits() -> None:
    c, _, _ = client(Core(up=False))
    r = c.post(
        "/chat",
        headers={**as_("anna"), "X-Assist-Fragment": "lines"},
        data={"csrf": "c1", "text": "Hallo"},
    )
    assert r.status_code == 200
    # Pattern 8 with the kit's code of a service that is not reachable (ASS-46).
    assert "data-waiting" not in r.text and 'data-as-code="PK-UPSTREAM-001"' in r.text
    assert "is not reachable right now" in r.text


@pytest.mark.req("AR-18")
def test_the_start_page_is_the_overview_and_leads_to_the_conversation() -> None:
    c, _, _ = client()
    r = c.get("/", headers=as_("anna"))
    assert r.status_code == 200 and 'href="/chat"' in r.text


@pytest.mark.req("AR-18")
def test_without_scripts_the_form_reloads_the_page() -> None:
    c, _, core = client()
    r = c.post("/chat", headers=as_("anna"), data={"csrf": "c1", "text": "Hallo"})
    assert r.status_code == 303 and r.headers["location"] == "/chat" and len(core.events) == 1


@pytest.mark.req("AR-18")
def test_the_window_asks_again_by_itself_and_is_redrawn_only_when_something_changed() -> None:
    c, _, _ = client()
    page = c.get("/chat", headers=as_("anna")).text
    # Nothing waits: the page still asks, so a later answer or note shows up.
    assert 'data-as-poll="/chat/lines?have=0-0"' in page and 'data-as-every="20"' in page
    assert c.get("/chat/lines?have=0-0", headers=as_("anna")).status_code == 204
    c.post(
        "/chat",
        headers={**as_("anna"), "X-Assist-Fragment": "lines"},
        data={"csrf": "c1", "text": "Hallo"},
    )
    r = c.get("/chat/lines?have=0-0", headers=as_("anna"))
    assert r.status_code == 200 and 'data-as-poll="/chat/lines?have=1-1"' in r.text
    assert 'data-as-every="2"' in r.text
    assert c.get("/chat/lines?have=1-1", headers=as_("anna")).status_code == 204
    assert answer(c, "web:anna", "Guten Tag.", "k1") == 200
    r = c.get("/chat/lines?have=1-1", headers=as_("anna"))
    assert r.status_code == 200 and "Guten Tag." in r.text


@pytest.mark.req("AR-18")
def test_the_newest_line_and_the_input_stay_in_view_and_enter_sends() -> None:
    c, _, _ = client()
    page = c.get("/chat", headers=as_("anna")).text
    assert 'id="lines"' in page and 'class="as-lines"' in page
    assert '<script src="/static/chat.js" defer></script>' in page
    script = (STATIC / "chat.js").read_text(encoding="utf-8")
    sheet = (STATIC / "assist.css").read_text(encoding="utf-8")
    assert ".as-lines" in sheet and "overflow-y: auto" in sheet
    # Enter sends; Shift+Enter breaks the line; an input method's Enter is left alone.
    assert "requestSubmit" in script and "shiftKey" in script and "isComposing" in script
    assert "scrollHeight" in script
