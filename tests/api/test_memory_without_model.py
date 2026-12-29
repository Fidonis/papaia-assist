"""Remembering and reminders without the model (ASS-47-A2, ASS-47-A3; F-ASS-09, F-ASS-12, ME-48).

The buttons "Merken" and "Erinnerung" at the field of the chat window open
forms that assist-api handles itself: nothing goes to assist-core, so nothing
needs the model gateway. They store in the same places and with the same
checks as every other way: the memory of the person (`Shared`) and the store
of reminders. The personal area creates an entry over Me v2 the same way.
A sentence "Erinnere mich …" in the window gives the card "Erinnerung
anlegen?" with the time the code read, and stores nothing before "Speichern".
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from app import states
from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core.memory import PERSONAL, PURPOSE_ASSISTANCE
from app.core.reminders import MemoryReminders
from app.core.shared import MemoryShared

from .asgi import Client
from .test_me_v2 import ITEMS, h, key
from .test_me_v2 import setup as me_setup

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "deploy" / "papaia-addon" / "papaia-app.yaml"
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)  # 15:00 in Berlin
TOKEN = "f" * 43
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"}), azp="assist-web"),
    "t-ben": Caller("ben", frozenset({"assist-member"}), azp="assist-web"),
}
HINT = "Merken und Erinnerungen gehen weiterhin über die Schaltflächen ‚Merken‘ und ‚Erinnerung‘."


class DownCore:
    """assist-core while the model gateway is down: it takes nothing in."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def deliver(self, event: dict[str, Any]) -> bool:
        self.events.append(event)
        return False


def client(**kw: Any) -> tuple[Client, Installation, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    kw.setdefault("core", DownCore())
    s = Installation(
        chat=MemoryWebChat(),
        shared=MemoryShared(),
        reminders=MemoryReminders(),
        audit=AuditLog(emit=rows.append),
        clock=lambda: FRIDAY,
        **kw,
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, rows


def as_(who: str = "anna", lang: str = "de", **extra: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer t-{who}",
        "Cookie": f"assist_csrf={TOKEN}",
        "Accept-Language": lang,
        **extra,
    }


def memory(s: Installation, who: str = "anna") -> list[Any]:
    assert s.shared is not None
    return [e for _, e in asyncio.run(s.shared.memory(who))]


def outbox(s: Installation) -> list[dict[str, Any]]:
    """The audit rows waiting in the outbox of the shared state (ADR 0051)."""
    assert isinstance(s.shared, MemoryShared)
    return list(s.shared.outbox)


def log_of(s: Installation, who: str = "anna") -> list[Any]:
    """The lines of the person's log of memory operations (ADR 0051)."""
    assert isinstance(s.shared, MemoryShared)
    return list(asyncio.run(s.shared.memory_log(who)))


def reminders(s: Installation, who: str = "anna") -> list[Any]:
    return asyncio.run(s.reminders.listing(who))


def lines(s: Installation, who: str = "anna") -> list[str]:
    return [ln.text for ln in asyncio.run(s.chat.lines(who))]


def core_of(s: Installation) -> DownCore:
    assert isinstance(s.core, DownCore)
    return s.core


# --- the buttons at the field --------------------------------------------------


@pytest.mark.req("FA-51", "FA-24")
def test_the_window_offers_remember_and_reminder_at_the_field() -> None:
    c, _, _ = client()
    html = c.get("/chat", headers=as_()).text
    assert re.search(r'<a [^>]*href="/chat\?card=memory"[^>]*>\s*Merken\s*</a>', html)
    assert re.search(r'<a [^>]*href="/chat\?card=reminder"[^>]*>\s*Erinnerung\s*</a>', html)
    en = c.get("/chat", headers=as_(lang="en")).text
    assert re.search(r'href="/chat\?card=memory"[^>]*>\s*Remember\s*</a>', en)


@pytest.mark.req("FA-51")
def test_the_remember_button_opens_the_form_with_its_label_sentence() -> None:
    c, s, _ = client()
    html = c.get("/chat?card=memory", headers=as_()).text
    form = html.split('action="/chat/memory"', 1)[1].split("</form>", 1)[0]
    assert re.search(r'<textarea[^>]*name="text"[^>]*maxlength="2000"[^>]*required', form)
    assert f'name="csrf" value="{TOKEN}"' in form
    assert "Gilt: Nur für Sie" in html and "Speichern" in form
    assert memory(s) == [] and core_of(s).events == []


# --- remembering through the form ---------------------------------------------


@pytest.mark.req("FA-51", "SE-52")
def test_an_entry_from_the_form_is_stored_while_the_model_gateway_is_down() -> None:
    c, s, rows = client()
    text = "Kunde Z will vormittags angerufen werden."
    r = c.post("/chat/memory", headers=as_(), data={"csrf": TOKEN, "text": text})
    assert r.status_code == 303 and r.headers["location"] == "/chat"
    [entry] = memory(s)
    assert entry.owner == "anna" and entry.content == text
    assert entry.label == PERSONAL and entry.purpose == PURPOSE_ASSISTANCE
    assert entry.confirmed and not entry.derived and entry.source_refs == ()
    assert core_of(s).events == []  # nothing went to the core, so nothing to the model
    assert "Gemerkt. Sie finden es in Mein Bereich unter ‚Gedächtnis‘." in lines(s)
    # With assist-db the row goes to the outbox with the person's log line (ADR 0051).
    assert rows == []
    [row] = outbox(s)
    assert row["operation"] == "memory_create" and row["effect"] == "write"
    assert row["sub"] == "anna" and row["correlation_id"]
    assert row["object_ref"]["type"] == "memory_entry"
    assert "Kunde" not in json.dumps(row)
    [line] = log_of(s)
    assert (line.operation, line.entry) == ("created", row["object_ref"]["id"])
    assert memory(s, "ben") == []


@pytest.mark.req("FA-51", "FA-53")
@pytest.mark.parametrize(
    ("data", "status"),
    [
        ({"text": "Ich war beim Arzt."}, 422),
        ({"text": "   "}, 422),
        ({"text": "x" * 2001}, 422),
        ({"text": "ok", "owner": "ben"}, 422),
        ({}, 422),
    ],
)
def test_the_form_runs_the_checks_of_every_entry(data: dict[str, str], status: int) -> None:
    c, s, rows = client()
    r = c.post("/chat/memory", headers=as_(), data={"csrf": TOKEN, **data})
    assert r.status_code == status
    assert memory(s) == [] and memory(s, "ben") == [] and rows == []


@pytest.mark.req("FA-53")
def test_a_blocked_topic_keeps_the_form_with_the_text_and_says_why() -> None:
    c, s, _ = client()
    r = c.post("/chat/memory", headers=as_(), data={"csrf": TOKEN, "text": "Ich war beim Arzt."})
    assert r.status_code == 422
    assert 'role="alert"' in r.text and "Ich war beim Arzt." in r.text
    assert memory(s) == []


@pytest.mark.req("FA-51")
def test_with_memory_off_the_form_stores_nothing() -> None:
    c, s, rows = client()
    s.settings_for("anna")["learning_mode"] = "off"
    r = c.post("/chat/memory", headers=as_(), data={"csrf": TOKEN, "text": "Kurze Antworten."})
    assert r.status_code == 409
    assert "Ihr Gedächtnis ist ausgeschaltet." in r.text
    assert memory(s) == [] and rows == []


@pytest.mark.req("SE-56")
def test_without_the_form_token_the_form_stores_nothing() -> None:
    c, s, _ = client()
    for path in ("/chat/memory", "/chat/reminders"):
        r = c.post(path, headers=as_(), data={"text": "Kurze Antworten."})
        assert r.status_code == 403
    assert memory(s) == [] and reminders(s) == []


# --- reminders through the form -----------------------------------------------


def remind(c: Client, **data: str) -> Any:
    body = {"csrf": TOKEN, "text": "die Rechnung", "date": "2026-11-21", "time": "09:00"}
    return c.post("/chat/reminders", headers=as_(), data={**body, **data})


@pytest.mark.req("FA-24")
def test_the_reminder_button_opens_the_form_with_date_time_and_repeat() -> None:
    c, s, _ = client()
    html = c.get("/chat?card=reminder", headers=as_()).text
    form = html.split('action="/chat/reminders"', 1)[1].split("</form>", 1)[0]
    assert re.search(r'<input[^>]*name="text"[^>]*maxlength="500"[^>]*required', form)
    assert re.search(r'<input[^>]*type="date"[^>]*name="date"[^>]*required', form)
    assert re.search(r'<input[^>]*type="time"[^>]*name="time"[^>]*required', form)
    assert re.search(r'<select[^>]*name="repeat"', form)
    assert "Erinnerung anlegen?" in html and "Zugestellt über: Chat" in html
    assert reminders(s) == [] and core_of(s).events == []


@pytest.mark.req("FA-24", "SE-52")
def test_a_reminder_from_the_form_is_stored_while_the_model_gateway_is_down() -> None:
    c, s, rows = client()
    r = remind(c)
    assert r.status_code == 303 and r.headers["location"] == "/chat"
    [saved] = reminders(s)
    assert saved.owner == "anna" and saved.text == "die Rechnung"
    assert saved.due_at == datetime(2026, 11, 21, 8, 0, tzinfo=UTC)  # 09:00 in Berlin
    assert saved.recurrence == "none" and saved.state == "geplant"
    assert core_of(s).events == []
    assert any(
        line.startswith("Erinnerung angelegt für Sa., 21.11.2026, 09:00.")
        and line.endswith("Sie finden sie in Mein Bereich unter ‚Erinnerungen‘.")
        for line in lines(s)
    ), lines(s)
    [row] = rows
    assert row["operation"] == "reminder_create" and row["effect"] == "write"
    assert row["object_ref"] == {"type": "reminder", "id": saved.id}
    assert "Rechnung" not in json.dumps(row)


@pytest.mark.req("FA-24")
def test_a_weekly_reminder_repeats_on_the_day_of_its_date() -> None:
    c, s, _ = client()
    assert remind(c, date="2026-11-23", time="08:00", repeat="weekly").status_code == 303
    [saved] = reminders(s)
    assert saved.recurrence == "weekly:mo"


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    ("data", "said"),
    [
        ({"time": ""}, "Wann soll ich Sie erinnern?"),
        ({"date": ""}, "Wann soll ich Sie erinnern?"),
        ({"date": "2026-11-20", "time": "08:00"}, "Dieser Zeitpunkt liegt in der Vergangenheit."),
        ({"date": "21.11.2026"}, "Wann soll ich Sie erinnern?"),
        ({"text": ""}, "Woran soll ich Sie erinnern?"),
        ({"text": "x" * 501}, "Woran soll ich Sie erinnern?"),
    ],
)
def test_a_reminder_without_a_valid_time_or_text_stores_nothing(
    data: dict[str, str], said: str
) -> None:
    c, s, rows = client()
    r = remind(c, **data)
    assert r.status_code == 422
    assert said in r.text and 'role="alert"' in r.text
    assert reminders(s) == [] and rows == []


@pytest.mark.req("FA-24")
@pytest.mark.parametrize("data", [{"repeat": "hourly"}, {"owner": "ben"}, {"time": "9 Uhr"}])
def test_unknown_fields_and_values_are_refused(data: dict[str, str]) -> None:
    c, s, _ = client()
    assert remind(c, **data).status_code == 422
    assert reminders(s) == [] and reminders(s, "ben") == []


@pytest.mark.req("FA-24")
def test_without_repeating_reminders_a_repeat_is_refused() -> None:
    c, s, _ = client(reminders_recurring=False)
    r = remind(c, repeat="daily")
    assert r.status_code == 422 and reminders(s) == []


@pytest.mark.req("FA-24")
def test_the_limit_of_open_reminders_holds_for_the_form() -> None:
    c, s, _ = client(reminders_max_active=1)
    assert remind(c).status_code == 303
    r = remind(c, text="der Anruf")
    assert r.status_code == 409 and "Höchstzahl" in r.text
    assert len(reminders(s)) == 1


# --- the sentence in the window -------------------------------------------------


@pytest.mark.req("FA-24")
def test_erinnere_mich_shows_the_card_with_the_time_the_code_read() -> None:
    c, s, _ = client()
    r = c.post(
        "/chat",
        headers=as_(**{"X-Assist-Fragment": "lines"}),
        data={"csrf": TOKEN, "text": "Erinnere mich morgen um 9 an die Rechnung"},
    )
    assert r.status_code == 200
    assert core_of(s).events == []  # read by code, not by the model
    assert "Erinnerung anlegen?" in r.text
    form = r.text.split('action="/chat/reminders"', 1)[1].split("</form>", 1)[0]
    assert re.search(r'name="text"[^>]*value="die Rechnung"', form)
    assert re.search(r'name="date"[^>]*value="2026-11-21"', form)
    assert re.search(r'name="time"[^>]*value="09:00"', form)
    assert reminders(s) == []  # nothing is stored before "Speichern"
    assert "Erinnere mich morgen um 9 an die Rechnung" in lines(s)


@pytest.mark.req("FA-24")
def test_without_a_time_the_card_leaves_the_fields_empty_and_required() -> None:
    c, s, _ = client()
    r = c.post(
        "/chat", headers=as_(), data={"csrf": TOKEN, "text": "Erinnere mich an die Rechnung"}
    )
    assert r.status_code == 200
    form = r.text.split('action="/chat/reminders"', 1)[1].split("</form>", 1)[0]
    assert re.search(r'name="date"[^>]*value=""[^>]*required', form)
    assert re.search(r'name="time"[^>]*value=""[^>]*required', form)
    assert reminders(s) == [] and core_of(s).events == []


@pytest.mark.req("AR-02")
@pytest.mark.parametrize(
    "text",
    [
        "Was steht heute an?",
        # A reminder on an occasion is not read by the time reader (F-ASS-13).
        "Erinnere mich, wenn im Archiv die Rechnung von Lieferant Y eingeht.",
        # The statement to remember takes its label from the turn's sources in the core.
        "Merk dir: Kunde Z will vormittags angerufen werden",
    ],
)
def test_any_other_sentence_still_goes_to_the_core(text: str) -> None:
    c, s, _ = client()
    r = c.post("/chat", headers=as_(), data={"csrf": TOKEN, "text": text})
    assert len(core_of(s).events) == 1
    assert "Erinnerung anlegen?" not in r.text


# --- the note on the missing model (pattern 8) ----------------------------------


@pytest.mark.req("AR-15")
@pytest.mark.parametrize("code", ["ASSIST-MODEL-UNAVAILABLE", "ASSIST-BUDGET-EXHAUSTED"])
def test_without_a_model_the_message_names_the_two_buttons(code: str) -> None:
    assert states.message(code, "de", "c0ffee-77").note == HINT
    assert "'Remember' and 'Reminder'" in str(states.message(code, "en", "c0ffee-77").note)


# --- the personal area (Me v2) --------------------------------------------------


@pytest.mark.req("FA-77", "FA-51")
def test_the_declaration_offers_create_for_the_memory() -> None:
    manifest = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    groups = {g["id"]: g for g in manifest["personal_settings"]["groups"]}
    assert "create" in groups["memory_entries"]["operations"]


def _me_create(body: object, **kw: Any) -> tuple[Any, Installation, list[dict[str, Any]]]:
    c, s, tokens = me_setup(**kw)
    rows: list[dict[str, Any]] = []
    s.audit._emit = rows.append  # noqa: SLF001 - collect the rows of this run
    t = tokens.token(sub="anna")
    r = c.post(ITEMS, headers=h(t, **{"Idempotency-Key": key()}), json=body)
    return r, s, rows


@pytest.mark.req("FA-77", "FA-51", "SE-52")
def test_the_personal_area_creates_an_entry_without_the_model() -> None:
    r, s, rows = _me_create({"text": "Kunde Z will vormittags angerufen werden."})
    assert r.status_code == 201, r.text
    item = r.json()["item"]
    assert item["fields"]["text"] == "Kunde Z will vormittags angerufen werden."
    assert item["fields"]["label"] == PERSONAL
    assert item["fields"]["origin"]["created_by"] == "person"
    assert r.headers["Location"] == f"{ITEMS}/{item['id']}"
    [entry] = memory(s)
    assert entry.confirmed and entry.purpose == PURPOSE_ASSISTANCE
    assert rows == []
    [row] = outbox(s)
    assert row["operation"] == "me_memory_create" and row["effect"] == "write"
    assert row["object_ref"] == {"type": "memory_entry", "id": str(item["id"])}
    assert "Kunde" not in json.dumps(row)
    [line] = log_of(s)
    assert (line.operation, line.entry) == ("created", str(item["id"]))
    assert isinstance(s.shared, MemoryShared)
    assert [a for _, a, _ in s.shared.me_journal] == ["memory.created"]


@pytest.mark.req("FA-77", "FA-53")
@pytest.mark.parametrize(
    ("body", "pointer", "code"),
    [
        ({"text": "Ich war beim Arzt."}, "/text", "not_allowed"),
        ({"text": "x" * 2001}, "/text", "too_long"),
        ({}, "/text", "required"),
        ({"text": "ok", "label": "oeffentlich"}, "/label", "read_only"),
        ({"text": "ok", "owner": "ben"}, "/owner", "unknown_key"),
    ],
)
def test_the_personal_area_runs_the_same_checks(body: object, pointer: str, code: str) -> None:
    r, s, rows = _me_create(body)
    assert r.status_code == 422
    assert (pointer, code) in {(e["pointer"], e["code"]) for e in r.json()["errors"]}
    assert memory(s) == [] and rows == []


@pytest.mark.req("FA-77", "FA-51")
def test_the_personal_area_stores_nothing_with_memory_off() -> None:
    c, s, tokens = me_setup()
    s.settings_for("anna")["learning_mode"] = "off"
    t = tokens.token(sub="anna")
    r = c.post(ITEMS, headers=h(t, **{"Idempotency-Key": key()}), json={"text": "Kurz."})
    assert r.status_code == 409 and r.json()["module_code"] == "ASSIST-MEMORY-OFF"
    assert memory(s) == []


def _place(html: str) -> tuple[int, bool]:
    """The place of a form card: the newest line that ends one, and whether it holds one."""
    found = re.search(r'<div id="as-cards" data-as-closed="(\d+)">(.?)', html, re.DOTALL)
    assert found is not None, html[-300:]
    return int(found[1]), "data-as-card=" in html


@pytest.mark.req("AR-18", "FA-51")
def test_only_a_message_or_a_saved_card_ends_the_form_card_of_a_window() -> None:
    """The page script keeps an unanswered card while this number stays (static/chat.js)."""
    c, s, _ = client()
    fragment = as_("anna", **{"X-Assist-Fragment": "lines"})
    said = {"csrf": TOKEN, "text": "Erinnere mich morgen um 9 an die Rechnung"}
    card, shown = _place(c.post("/chat", headers=fragment, data=said).text)
    assert shown

    def asked(have: str = "0-0") -> tuple[int, bool]:
        r = c.get(f"/chat/lines?have={have}", headers=fragment)
        assert r.status_code == 200
        return _place(r.text)

    # The window asks with the mark from before the message: no card, but nothing ended it.
    assert asked() == (card, False)
    # A notice, an answer and a due reminder end nothing.
    asyncio.run(s.chat.add("anna", "assistant", "Erinnerung: Angebot", "reminder-x"))
    asyncio.run(s.chat.add("anna", "error", "PK-INTERNAL-001 c-1", "e-1"))
    asyncio.run(s.chat.notice("anna", "Fertig", "", "d-1", {}))
    assert asked() == (card, False)
    # Saved here or in another tab: the card goes in every window.
    form = {"csrf": TOKEN, "text": "die Rechnung", "date": "2026-11-21", "time": "09:00"}
    assert c.post("/chat/reminders", headers=as_(), data=form).status_code == 303
    saved, _ = asked()
    assert saved > card
    assert (
        c.post("/chat/memory", headers=as_(), data={"csrf": TOKEN, "text": "X"}).status_code == 303
    )
    remembered, _ = asked()
    assert remembered > saved
    # So does the person's next message.
    c.post("/chat", headers=fragment, data={"csrf": TOKEN, "text": "Hallo"})
    assert asked()[0] > remembered
