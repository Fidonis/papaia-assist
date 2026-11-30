"""Reminders from the conversation in the chat window, with a scripted model (ASS-13-A1, ASS-18-A5).

The person writes in the window; a stand-in of assist-core runs the real turn
with a scripted planner and sends its answer back signed, as assist-core does.
assist-api resolves the expression of time with the code's time reader and
shows the card or the list; a reminder is saved or moved only by the
person's button on the card, with one audit row and never with its text.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.addressing import Addressing
from app.channels.codec import decode_event, encode_send, signed
from app.channels.web import MemoryWebChat
from app.core import reminders as rem
from app.core.audience import Member, Room, room_profile
from app.core.content import DataClass
from app.core.reminder_intents import CREATE_TOOL, LIST_TOOL, MOVE_TOOL, ReminderActs
from app.core.reminders import MemoryReminders
from app.core.turn import PlannerStep, Proposal, TurnPorts, handle_message
from app.core.turn_gate import LocalGate, TurnContext
from app.errors import message

from .asgi import Client

SECRET = "whsec_" + "QkJC" * 8
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)  # Friday, 15:00 in Berlin
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"}), azp="assist-web"),
    "t-ben": Caller("ben", frozenset({"assist-member"}), azp="assist-web"),
}
BOT = "fido"


class Clock:
    def __init__(self) -> None:
        self.at = FRIDAY

    def __call__(self) -> datetime:
        return self.at


class Script:
    """The scripted model: the planner steps of the next turn."""

    def __init__(self) -> None:
        self.steps: list[PlannerStep] = []

    async def plan(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
        del messages, tools
        return self.steps.pop(0) if self.steps else PlannerStep("Gut.", ())


class Nothing:
    async def calendar_today(self) -> list[Any]:
        return []

    async def mail_unread(self) -> list[Any]:
        return []


class Core:
    """assist-core in small: the real turn for the event, its sends signed back."""

    def __init__(self, script: Script) -> None:
        self.script = script
        self.events: list[dict[str, Any]] = []

    async def deliver(self, event: dict[str, Any]) -> bool:
        self.events.append(event)
        return True

    def run(self, c: Client, *, lang: str = "de") -> list[int]:
        e, _, _ = decode_event(self.events.pop(0))
        members = (
            Member(e.sender_id, frozenset({"staff"}), linked=True),
            Member(BOT, frozenset({"staff"}), linked=True),
        )
        profile = room_profile(
            Room(e.room, members, DataClass.CONFIDENTIAL, 0, False), frozenset({"staff"})
        )
        ctx = TurnContext(
            assistant="vera",
            name="Vera",
            principal=e.sender_id,
            lang=lang,
            addressing=Addressing(BOT, ("Vera",)),
            profiles={e.room: profile},
            dm_room=e.room,
            disclosed=frozenset({e.room}),
        )
        ports = TurnPorts(
            self.script,
            Reader(),
            LocalGate(ctx, Nothing()),  # type: ignore[arg-type]
            lambda k, f: None,
            reminder_acts=ReminderActs(lang),
        )
        result = asyncio.run(handle_message(e, ctx, ports))
        codes = []
        for o in result.outgoing:
            ce = encode_send(o.room, o.text, o.key, source="assist-core", action=o.action)
            body, headers = signed(ce, SECRET, now=int(time.time()))
            codes.append(c.post("/channel/send", content=body, headers=headers).status_code)
        return codes


class Reader:
    async def read_text(self, task: str, text: str) -> object:
        return {}


def _client() -> tuple[Client, Installation, Core, Clock, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    clock = Clock()
    core = Core(Script())
    s = Installation(
        chat=MemoryWebChat(),
        core=core,
        channel_secret=SECRET,
        reminders=MemoryReminders(),
        reminders_max_active=3,
        clock=clock,
        audit=AuditLog(emit=rows.append),
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, core, clock, rows


def as_(who: str, lang: str = "de") -> dict[str, str]:
    return {
        "Authorization": f"Bearer t-{who}",
        "Cookie": "assist_csrf=c1",
        "Accept-Language": lang,
    }


def ask(c: Client, core: Core, text: str, *steps: PlannerStep, lang: str = "de") -> list[int]:
    core.script.steps = list(steps)
    r = c.post("/chat", headers=as_("anna", lang), data={"csrf": "c1", "text": text})
    assert r.status_code in (200, 303)
    return core.run(c, lang=lang)


def call(tool: str, args: dict[str, Any], answer: str) -> tuple[PlannerStep, PlannerStep]:
    return PlannerStep(None, (Proposal(tool, args),)), PlannerStep(answer, ())


def page(c: Client, who: str = "anna", lang: str = "de") -> str:
    return c.get("/chat/lines", headers=as_(who, lang)).text


def operations(rows: list[dict[str, Any]]) -> list[str]:
    return [str(r.get("operation", "")) for r in rows if r.get("operation")]


def _seed(s: Installation, *items: tuple[str, datetime]) -> list[rem.Reminder]:
    async def go() -> list[rem.Reminder]:
        return [
            await s.reminders.create("anna", text, at, "Europe/Berlin", max_active=50)
            for text, at in items
        ]

    return asyncio.run(go())


# --- ASS-13-A1 -----------------------------------------------------------------


@pytest.mark.req("FA-61", "FA-24", "SE-52")
def test_ass_13_a1_the_model_wish_gives_a_card_and_saving_needs_the_button() -> None:
    c, s, core, _, rows = _client()
    assert ask(
        c,
        core,
        "Sag mir morgen um neun Bescheid, die Blumen zu gießen",
        *call(CREATE_TOOL, {"text": "Blumen gießen", "zeitausdruck": "morgen um neun"}, "Gern."),
    ) == [200, 200]
    html = page(c)
    # The card with the moment the time reader resolved: Saturday, 09:00 local time.
    assert 'data-as-card="reminder-proposed"' in html
    assert "Blumen gießen" in html and "Samstag, 21.11.2026, 09:00" in html
    for button in ("Speichern", "Ändern", "Verwerfen"):
        assert button in html
    # Nothing is stored before the button, and nothing is audited.
    assert asyncio.run(s.reminders.listing("anna")) == []
    assert operations(rows) == []
    # The card's own form is what saves: text, date and time as shown.
    r = c.post(
        "/chat/reminders",
        headers=as_("anna"),
        data={
            "csrf": "c1",
            "text": "Blumen gießen",
            "date": "2026-11-21",
            "time": "09:00",
            "repeat": "none",
        },
    )
    assert r.status_code == 303
    [saved] = asyncio.run(s.reminders.listing("anna"))
    assert (saved.text, saved.due_at) == ("Blumen gießen", datetime(2026, 11, 21, 8, tzinfo=UTC))
    assert operations(rows) == ["reminder_create"]
    assert "Blumen" not in json.dumps(rows)


@pytest.mark.req("FA-61")
def test_the_card_hands_its_values_to_the_save_form_and_to_change() -> None:
    c, _, core, _, _ = _client()
    ask(
        c,
        core,
        "Jeden Montag um 8 bitte an den Wochenplan denken",
        *call(CREATE_TOOL, {"text": "Wochenplan", "zeitausdruck": "jeden Montag um 8"}, "Gern."),
    )
    html = page(c)
    for field in (
        'name="text" value="Wochenplan"',
        'name="date" value="2026-11-23"',
        'name="time" value="08:00"',
        'name="repeat" value="weekly"',
    ):
        assert field in html
    assert 'action="/chat/reminders"' in html
    change = "/chat?card=reminder&amp;text=Wochenplan&amp;date=2026-11-23&amp;time=08%3A00"
    assert change in html
    # "Ändern" opens the card's form with these values, still nothing stored.
    form = c.get(
        "/chat?card=reminder&text=Wochenplan&date=2026-11-23&time=08%3A00&repeat=weekly",
        headers=as_("anna"),
    ).text
    assert 'value="Wochenplan"' in form and 'value="2026-11-23"' in form


@pytest.mark.req("FA-61", "SE-13")
def test_the_card_shows_the_text_as_text_never_as_markup() -> None:
    c, _, core, _, _ = _client()
    ask(
        c,
        core,
        "Denk morgen an die Rechnung",
        *call(CREATE_TOOL, {"text": "<b>Rechnung</b>", "zeitausdruck": "morgen um 9"}, "Gern."),
    )
    html = page(c)
    assert "<b>Rechnung</b>" not in html and "&lt;b&gt;Rechnung&lt;/b&gt;" in html


@pytest.mark.req("FA-61", "FA-24")
@pytest.mark.parametrize(
    ("when", "code"),
    [("irgendwann", "ASSIST-REMINDER-WHEN"), ("heute um 9", "ASSIST-REMINDER-PAST")],
)
def test_an_unreadable_or_past_time_gives_a_question_and_no_card(when: str, code: str) -> None:
    c, s, core, _, rows = _client()
    ask(
        c,
        core,
        "Bitte an die Rechnung denken",
        *call(CREATE_TOOL, {"text": "Rechnung", "zeitausdruck": when}, "Gern."),
    )
    html = page(c)
    assert "data-as-card" not in html
    assert message(code, "de").split(".")[0] in html
    assert asyncio.run(s.reminders.listing("anna")) == []
    assert operations(rows) == []


@pytest.mark.req("FA-61")
def test_discarding_the_card_stores_nothing_and_ends_its_buttons() -> None:
    c, s, core, _, rows = _client()
    ask(
        c,
        core,
        "Bitte an die Rechnung denken",
        *call(CREATE_TOOL, {"text": "Rechnung", "zeitausdruck": "morgen um 9"}, "Gern."),
    )
    r = c.post("/chat/reminders/discard", headers=as_("anna"), data={"csrf": "c1"})
    assert r.status_code == 303
    html = page(c)
    assert "Verworfen. Es wurde nichts gespeichert." in html
    assert 'action="/chat/reminders"' not in html
    assert asyncio.run(s.reminders.listing("anna")) == []
    assert operations(rows) == []
    assert (
        c.post("/chat/reminders/discard", headers=as_("anna"), data={"csrf": "x"}).status_code
        == 403
    )


# --- ASS-18-A5 -----------------------------------------------------------------


@pytest.mark.req("FA-61", "SE-52")
def test_ass_18_a5_the_list_in_the_conversation_and_a_move_with_a_confirmation_card() -> None:
    c, s, core, _, rows = _client()
    bill, flowers = _seed(
        s,
        ("Rechnung bezahlen", FRIDAY + timedelta(days=1)),
        ("Blumen gießen", FRIDAY + timedelta(days=2)),
    )
    ask(c, core, "Welche Erinnerungen habe ich?", *call(LIST_TOOL, {}, "Hier."))
    html = page(c)
    assert "Ihre Erinnerungen:" in html
    assert "Rechnung bezahlen: Kommt am Samstag, 21.11.2026, 15:00" in html
    assert "Blumen gießen: Kommt am Sonntag, 22.11.2026, 15:00" in html
    ask(
        c,
        core,
        "Schieb die Rechnung auf Montag um 10",
        *call(MOVE_TOOL, {"ziel": "Rechnung", "zeitausdruck": "Montag um 10"}, "Bitte bestätigen."),
    )
    html = page(c)
    assert 'data-as-card="reminder-move"' in html
    assert "Rechnung bezahlen" in html and "Montag, 23.11.2026, 10:00" in html
    # Nothing moved before the confirmation.
    assert asyncio.run(s.reminders.get("anna", bill.id)) == bill
    assert operations(rows) == []
    r = c.post(
        "/chat/reminders/move",
        headers=as_("anna"),
        data={
            "csrf": "c1",
            "id": bill.id,
            "version": str(bill.version),
            "due": "2026-11-23T09:00:00Z",
        },
    )
    assert r.status_code == 303
    moved = asyncio.run(s.reminders.get("anna", bill.id))
    assert moved is not None
    assert (moved.state, moved.due_at) == ("verschoben", datetime(2026, 11, 23, 9, tzinfo=UTC))
    assert asyncio.run(s.reminders.get("anna", flowers.id)) == flowers
    assert operations(rows) == ["reminder_postpone"]
    assert "Rechnung" not in json.dumps(rows)
    assert "Erinnerung verschoben auf Mo., 23.11.2026, 10:00" in page(c)


@pytest.mark.req("FA-61")
def test_a_move_needs_one_matching_reminder_else_a_question() -> None:
    c, s, core, _, _ = _client()
    _seed(
        s,
        ("Rechnung A", FRIDAY + timedelta(days=1)),
        ("Rechnung B", FRIDAY + timedelta(days=2)),
    )
    ask(
        c,
        core,
        "Schieb die Rechnung",
        *call(MOVE_TOOL, {"ziel": "Rechnung", "zeitausdruck": "Montag um 10"}, "Welche?"),
    )
    html = page(c)
    assert "data-as-card" not in html
    assert "Welche Erinnerung meinen Sie?" in html


@pytest.mark.req("FA-61", "SE-10")
def test_the_move_form_acts_only_on_the_own_reminder_with_the_read_version() -> None:
    c, s, _, _, rows = _client()
    [bill] = _seed(s, ("Rechnung", FRIDAY + timedelta(days=1)))
    form = {
        "csrf": "c1",
        "id": bill.id,
        "version": str(bill.version),
        "due": "2026-11-23T09:00:00Z",
    }
    # Another person's form names anna's reminder: it is unknown to her.
    r = c.post("/chat/reminders/move", headers=as_("ben"), data=form)
    assert r.status_code == 303
    assert asyncio.run(s.reminders.get("anna", bill.id)) == bill
    assert "Diese Erinnerung gibt es nicht mehr." in page(c, "ben")
    # A stale version moves nothing.
    r = c.post("/chat/reminders/move", headers=as_("anna"), data={**form, "version": "7"})
    assert asyncio.run(s.reminders.get("anna", bill.id)) == bill
    assert "inzwischen geändert" in page(c)
    # A moment in the past moves nothing.
    past = {**form, "due": "2026-11-20T08:00:00Z"}
    c.post("/chat/reminders/move", headers=as_("anna"), data=past)
    assert asyncio.run(s.reminders.get("anna", bill.id)) == bill
    assert operations(rows) == []


@pytest.mark.req("FA-61", "AR-02")
@pytest.mark.parametrize(
    "form",
    [
        {"id": "x" * 32, "version": "1", "due": "2026-11-23T09:00:00Z"},
        {"id": "a" * 32, "version": "one", "due": "2026-11-23T09:00:00Z"},
        {"id": "a" * 32, "version": "1", "due": "Montag"},
        {"id": "a" * 32, "version": "1", "due": "2026-11-23T09:00:00Z", "owner": "anna"},
        {"id": "a" * 32, "version": "1"},
    ],
)
def test_the_move_form_takes_exactly_its_fields(form: dict[str, str]) -> None:
    c, _, _, _, rows = _client()
    r = c.post("/chat/reminders/move", headers=as_("anna"), data={"csrf": "c1", **form})
    assert r.status_code == 422
    assert operations(rows) == []
    no_token = c.post("/chat/reminders/move", headers=as_("anna"), data=form)
    assert no_token.status_code == 403


@pytest.mark.req("FA-61")
def test_the_english_list_follows_the_language_of_the_person() -> None:
    c, s, core, _, _ = _client()
    _seed(s, ("Pay the bill", FRIDAY + timedelta(days=1)))
    ask(c, core, "Show my reminders", *call(LIST_TOOL, {}, "Here."), lang="en")
    html = page(c, lang="en")
    assert "Your reminders:" in html and "Pay the bill: Due on Saturday" in html


# --- the channel ---------------------------------------------------------------


def _send(c: Client, room: str, action: dict[str, Any], key: str = "") -> int:
    key = key or uuid.uuid4().hex
    ce = encode_send(room, "x", key, source="assist-core", action=action)
    body, headers = signed(ce, SECRET, now=int(time.time()))
    return c.post("/channel/send", content=body, headers=headers).status_code


@pytest.mark.req("AR-08", "SE-10")
def test_a_reminder_wish_goes_only_to_the_direct_window_of_its_person() -> None:
    c, s, _, _, _ = _client()
    _seed(s, ("Rechnung", FRIDAY + timedelta(days=1)))
    listed = {"kind": "reminder_list", "lang": "de"}
    # Never to a group room, and nothing malformed.
    assert _send(c, "room:" + "a" * 32, listed) == 422
    assert _send(c, "web:anna", {**listed, "owner": "ben"}) == 422
    assert _send(c, "web:anna", {**listed, "lang": "fr"}) == 422
    # Anna's list goes to anna's window only.
    assert _send(c, "web:anna", listed) == 200
    assert "Rechnung" in page(c, "anna")
    assert "Rechnung" not in page(c, "ben")
    # Ben's window lists ben's reminders: none.
    assert _send(c, "web:ben", listed) == 200
    assert "Sie haben keine Erinnerungen geplant." in page(c, "ben")


@pytest.mark.req("AR-08", "NF-09")
def test_a_repeated_wish_shows_one_card() -> None:
    c, _, _, _, _ = _client()
    wish = {"kind": "reminder_create", "lang": "de", "text": "Rechnung", "when": "morgen um 9"}
    assert _send(c, "web:anna", wish, "k1") == 200
    assert _send(c, "web:anna", wish, "k1") == 200
    assert page(c).count('data-as-card="reminder-proposed"') == 1
