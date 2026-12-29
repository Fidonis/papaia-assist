"""The card of remembering in the chat window (ASS-05-A1, ASS-12-A1; F-ASS-08).

assist-core sends the card over the signed channel contract with its code and
the content; the window draws it as a card with its buttons. A button sends
the fixed answer as the person's own message, so the core decides, never the
window. Only the newest line keeps its buttons, and "Rückgängig" goes after
its window.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.channels.codec import encode_send, send_card, signed
from app.channels.web import MemoryWebChat
from app.core.memory_capture import CARD_PROPOSED, CARD_SAVED, CARD_SUGGESTED, UNDO_S

from .asgi import Client

SECRET = "whsec_" + "QkJC" * 8
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"})),
    "t-ben": Caller("ben", frozenset({"assist-member"})),
}
X = "Kunde Z möchte vormittags angerufen werden."


class Core:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def deliver(self, event: dict[str, Any]) -> bool:
        self.events.append(event)
        return True


def client() -> tuple[Client, Installation, Core]:
    core = Core()
    s = Installation(chat=MemoryWebChat(), core=core, channel_secret=SECRET)
    return Client(create_app(s, StaticVerifier(TOKENS))), s, core


def as_(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer t-{who}", "Cookie": "assist_csrf=c1", "Accept-Language": "de"}


def card(
    c: Client, code: str, content: str, key: str, *, text: str = "Karte", label: str = "persoenlich"
) -> int:
    sent = encode_send(
        "web:anna", text, key, source="assist-core", code=code, card=content, label=label
    )
    body, headers = signed(
        sent,
        SECRET,
        now=int(time.time()),
    )
    return c.post("/channel/send", content=body, headers=headers).status_code


@pytest.mark.req("FA-51", "AR-08")
def test_a_proposed_card_shows_the_content_with_save_change_and_discard() -> None:
    c, _, _ = client()
    assert card(c, CARD_PROPOSED, X, "k1") == 200
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert X in html and 'data-as-card="proposed"' in html
    assert ">Speichern<" in html and ">Verwerfen<" in html
    # "Ändern" puts the text into the field to be edited; it sends nothing.
    assert f'data-as-example="Ändern: {X}"' in html
    assert "Gilt: Nur für Sie" in html


@pytest.mark.req("FA-50")
def test_the_card_names_the_label_in_words_never_its_value() -> None:
    c, _, _ = client()
    assert card(c, CARD_PROPOSED, X, "k1", label="quelle") == 200
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert "Gilt: Nur solange Sie die Quelle sehen dürfen" in html and "quelle" not in html


@pytest.mark.req("FA-52", "AR-08")
def test_a_saved_card_offers_change_and_undo_and_the_way_to_my_area() -> None:
    c, _, _ = client()
    assert card(c, CARD_SAVED, X, "k1") == 200
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert X in html and 'data-as-card="saved"' in html
    assert ">Rückgängig<" in html and f'data-as-example="Ändern: {X}"' in html
    assert "Mein Bereich" in html


@pytest.mark.req("FA-51")
def test_a_suggestion_asks_shall_i_remember_this_with_yes_and_no() -> None:
    c, _, _ = client()
    assert card(c, CARD_SUGGESTED, X, "k1") == 200
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert "Soll ich mir das merken?" in html and X in html
    assert ">Ja<" in html and ">Nein<" in html


@pytest.mark.req("FA-52", "SE-56")
def test_a_button_sends_the_fixed_answer_as_the_persons_message_with_the_form_token() -> None:
    c, _, core = client()
    card(c, CARD_SAVED, X, "k1")
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert 'name="csrf" value="c1"' in html and 'name="text" value="Rückgängig"' in html
    r = c.post("/chat", headers=as_("anna"), data={"csrf": "c1", "text": "Rückgängig"})
    assert r.status_code == 303
    [event] = core.events
    assert event["data"]["text"] == "Rückgängig" and event["data"]["sender_id"] == "anna"


@pytest.mark.req("AR-08", "SE-10")
def test_only_the_newest_line_keeps_its_buttons_and_only_for_its_person() -> None:
    c, s, _ = client()
    card(c, CARD_PROPOSED, X, "k1")
    asyncio.run(s.chat.add("anna", "person", "Wie spät ist es?", "k2"))
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert X in html and ">Speichern<" not in html
    assert X not in c.get("/chat/lines", headers=as_("ben")).text


@pytest.mark.req("FA-52")
def test_undo_leaves_the_card_after_its_window(monkeypatch: pytest.MonkeyPatch) -> None:
    c, _, _ = client()
    card(c, CARD_SAVED, X, "k1")
    later = time.time() + UNDO_S + 2
    monkeypatch.setattr("app.routers.ui_chat.time.time", lambda: later)
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert X in html and ">Rückgängig<" not in html


@pytest.mark.req("AR-08")
@pytest.mark.parametrize(
    ("code", "content"),
    [(CARD_SAVED, ""), (CARD_SAVED, "x" * 2001), ("ASSIST-MEMORY-STORED", X)],
)
def test_a_card_without_valid_content_or_with_an_unknown_code_is_shown_as_text(
    code: str, content: str
) -> None:
    c, _, _ = client()
    assert card(c, code, content, "k1", text="Nur Text") == 200
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert "Nur Text" in html and "data-as-card" not in html


def test_the_card_of_a_send_request_is_read_only_when_it_is_valid() -> None:
    ok = encode_send(
        "web:anna", "t", "k", source="assist-core", code=CARD_SAVED, card=X, label="persoenlich"
    )
    assert send_card(ok) == (CARD_SAVED, "persoenlich", X)
    plain = encode_send("web:anna", "t", "k", source="assist-core")
    assert send_card(plain) is None
    for content, label in (("a\x00b", "persoenlich"), (X, "oeffentlich"), (X, "")):
        bad = encode_send(
            "web:anna", "t", "k", source="assist-core", code=CARD_SAVED, card=content, label=label
        )
        assert send_card(bad) is None


@pytest.mark.req("FA-52", "FA-54")
def test_the_card_of_an_entry_that_is_not_used_says_so_and_names_the_way() -> None:
    c, _, _ = client()
    for code in (CARD_PROPOSED, CARD_SAVED):
        assert card(c, code, X, f"k-{code}", label="quelle-ungeprueft") == 200
    page = c.get("/chat", headers=as_("anna")).text
    assert "Gespeichert, aber nicht genutzt." in page and "Gemerkt." not in page
    assert "Speichern Sie ihn stattdessen über die Schaltfläche ‚Merken‘" in page
    assert "quelle-ungeprueft" not in page and "Gilt: Assistant" not in page
