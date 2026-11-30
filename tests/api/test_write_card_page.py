"""The card of a writing tool in the chat window (ASS-30-A1, PLT-59-A2; F-ASS-25).

assist-core sends the card over the signed channel contract with its code and
its parts; the window draws it with "Abbrechen" first and focused, and
"Ausführen". A button sends the fixed answer as the person's own message, so
assist-core and the gate decide, never the window.
"""

from __future__ import annotations

import asyncio

import pytest

from app.channels.codec import encode_send, send_card
from app.core.memory_capture import CARD_SAVED
from app.core.write_card import CARD_LABEL, CARD_WRITE

from .test_memory_card import as_, card, client

PARTS = (
    "Bestätigen: Schlagwort setzen · Anbindung: Archiv · Ziel: Vertrag Anna (D-a)"
    " · Neues Schlagwort: S"
)


@pytest.mark.req("SE-22", "AR-08")
def test_the_card_shows_action_target_and_value_with_cancel_first_and_focused() -> None:
    c, _, _ = client()
    assert card(c, CARD_WRITE, PARTS, "k1", label=CARD_LABEL) == 200
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert 'data-as-card="write"' in html and "Bestätigen: Schlagwort setzen" in html
    # The parts are the confirmation pattern's description list (term: value).
    assert "<dt>Ziel</dt><dd>Vertrag Anna (D-a)</dd>" in html
    assert "<dt>Neues Schlagwort</dt><dd>S</dd>" in html
    assert "Assistant handelt dabei in Ihrem Namen." in html
    # The default focus is on "Abbrechen", never on the button that carries it out.
    cancel, execute = html.index(">Abbrechen<"), html.index(">Ausführen<")
    assert cancel < execute
    assert html[:cancel].rsplit("<button", 1)[1].rstrip().endswith("autofocus")


@pytest.mark.req("SE-22", "SE-56")
def test_execute_goes_to_the_core_as_the_persons_own_message_with_the_form_token() -> None:
    c, _, core = client()
    card(c, CARD_WRITE, PARTS, "k1", label=CARD_LABEL)
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert 'name="text" value="Ausführen"' in html and 'name="csrf" value="c1"' in html
    assert c.post("/chat", headers=as_("anna"), data={"text": "Ausführen"}).status_code != 303
    assert core.events == []
    r = c.post("/chat", headers=as_("anna"), data={"csrf": "c1", "text": "Ausführen"})
    assert r.status_code == 303
    [event] = core.events
    assert event["data"]["text"] == "Ausführen" and event["data"]["sender_id"] == "anna"


@pytest.mark.req("SE-10", "SE-22")
def test_only_the_person_sees_her_card_and_only_the_newest_line_has_buttons() -> None:
    c, s, _ = client()
    card(c, CARD_WRITE, PARTS, "k1", label=CARD_LABEL)
    assert "Vertrag Anna" not in c.get("/chat/lines", headers=as_("ben")).text
    asyncio.run(s.chat.add("anna", "person", "Was steht heute an?", "k2"))
    html = c.get("/chat/lines", headers=as_("anna")).text
    assert "Vertrag Anna" in html and ">Ausführen<" not in html


@pytest.mark.req("AR-08")
def test_a_write_card_needs_its_own_label_and_valid_parts() -> None:
    ok = encode_send(
        "web:anna", "t", "k", source="assist-core", code=CARD_WRITE, card=PARTS, label=CARD_LABEL
    )
    assert send_card(ok) == (CARD_WRITE, CARD_LABEL, PARTS)
    for code, content, label in (
        (CARD_WRITE, PARTS, "persoenlich"),
        (CARD_SAVED, PARTS, CARD_LABEL),
        (CARD_WRITE, "a\x00b", CARD_LABEL),
    ):
        bad = encode_send(
            "web:anna", "t", "k", source="assist-core", code=code, card=content, label=label
        )
        assert send_card(bad) is None
