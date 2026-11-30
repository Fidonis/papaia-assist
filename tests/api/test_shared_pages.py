"""Pages on the state they share with assist-core (ADR 0019, FA-76, FA-77, FA-52)."""

from __future__ import annotations

import asyncio

import pytest

from app.api.app import create_app
from app.api.auth import StaticVerifier
from app.api.state import Installation
from app.core.memory import MemoryEntry
from app.core.shared import ACTION, READ, MemoryShared

from .asgi import Client
from .test_pages import TOKENS, signed_in


def client() -> tuple[Client, Installation, MemoryShared]:
    shared = MemoryShared()
    s = Installation(shared=shared)
    return Client(create_app(s, StaticVerifier(TOKENS))), s, shared


def entry(owner: str, text: str) -> MemoryEntry:
    return MemoryEntry(owner, text, "preference", "!dm", "$1", 0, "persoenlich", True, None, False)


@pytest.mark.req("FA-77")
def test_a_change_on_the_settings_page_reaches_the_turns() -> None:
    c, _, shared = client()
    r = c.post(
        "/settings",
        headers=signed_in(),
        data={"csrf": "c1", "learning_mode": "off", "level:mail.draft": "1"},
    )
    assert r.status_code == 303
    stored = asyncio.run(shared.settings("anna"))
    assert stored is not None
    assert stored["learning_mode"] == "off" and stored["levels"]["mail.draft"] == 1


@pytest.mark.req("FA-77")
def test_the_settings_page_shows_what_is_stored() -> None:
    c, s, shared = client()
    body = {**s.settings_for("anna"), "learning_mode": "silent"}
    s.settings.clear()  # a new process of assist-api
    asyncio.run(shared.save_settings("anna", body))
    r = c.get("/api/v1/me/settings", headers={"Authorization": "Bearer t-anna"})
    assert r.json()["learning_mode"] == "silent"


@pytest.mark.req("FA-76", "FA-52")
def test_transparency_page_shows_what_the_chat_read_did_and_remembers() -> None:
    c, _, shared = client()
    asyncio.run(shared.record("anna", READ, {"day": "2026-11-18", "source": "mail"}))
    asyncio.run(
        shared.record(
            "anna",
            ACTION,
            {
                "action": "mail.draft",
                "origin": "chat",
                "undo": "Delete the draft in the drafts folder.",
            },
        )
    )
    asyncio.run(shared.record("ben", READ, {"day": "2026-11-18", "source": "calendar"}))
    asyncio.run(shared.remember(entry("anna", "Antworten bitte kurz")))
    asyncio.run(shared.remember(entry("ben", "Ben mag Tee")))
    html = c.get("/transparency", headers=signed_in(**{"Accept-Language": "de"})).text
    for text in (
        # The day and its sources as one row of the description list.
        '<dt data-day="2026-11-18">2026-11-18</dt><dd>mail</dd>',
        "mail.draft",
        "Entwurf im Ordner Entwürfe löschen",
    ):
        assert text in html
    # The entries are shown in the personal area only (ASS-08-A6).
    assert "Antworten bitte kurz" not in html
    assert "calendar" not in html and "Ben mag Tee" not in html


@pytest.mark.req("FA-52")
def test_the_page_offers_no_second_way_to_delete_an_entry() -> None:
    """ASS-08-A6: entries are deleted in the personal area or in the chat, not here."""
    c, _, shared = client()
    mine = asyncio.run(shared.remember(entry("anna", "Antworten bitte kurz")))
    r = c.post("/transparency/forget", headers=signed_in(), data={"csrf": "c1", "entry": str(mine)})
    assert r.status_code in (404, 405)
    assert len(asyncio.run(shared.memory("anna"))) == 1


@pytest.mark.req("FA-03", "FA-05")
def test_the_person_names_the_assistant_on_the_settings_page() -> None:
    c, _, shared = client()
    page = c.get("/settings", headers=signed_in())
    assert 'name="assistant_name"' in page.text and 'value="Fido"' in page.text
    r = c.post("/settings", headers=signed_in(), data={"csrf": "c1", "assistant_name": "Lotte"})
    assert r.status_code == 303
    stored = asyncio.run(shared.settings("anna"))
    assert stored is not None and stored["assistant_name"] == "Lotte"


@pytest.mark.req("FA-05")
def test_a_misleading_name_is_refused_and_nothing_is_stored() -> None:
    c, _, shared = client()
    r = c.post("/settings", headers=signed_in(), data={"csrf": "c1", "assistant_name": "Admin"})
    assert r.status_code == 422
    assert asyncio.run(shared.settings("anna")) is None
