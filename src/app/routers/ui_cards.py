"""Remembering and reminders in the chat window without the model (F-ASS-09, F-ASS-12; ASS-47).

The buttons "Merken" and "Erinnerung" at the field open a card with a form;
a sentence that opens with a fixed phrase of reminding ("Erinnere mich …",
`app.core.triggers`) opens the card "Erinnerung anlegen?" with the date and
time the code's time reader found. assist-api handles both itself: nothing
goes to assist-core, so nothing needs the model gateway.

A wish of the model about the person's reminders (ADR 0062) reaches the
window from assist-core as an action of its send. assist-api resolves the
expression of time with the code's time reader, never with a moment of the
model, and keeps the card "Erinnerung anlegen?" or the card that confirms a
move as a line of the conversation; the list of reminders is a plain line.
Only the buttons of a card change anything: "Speichern" posts the card's
values to the same form as the button "Erinnerung", "Verschieben" moves with
the version the card read.

Saving stores in the same places and with the same checks as every other
way: the memory through `Installation.write_memory` (as "Eintrag anlegen" in
the personal area), reminders through the store of reminders with the field
checks of the personal area (`app.api.me_reminders.check`) and the limit of
open reminders. Nothing is stored before "Speichern". Every save writes one
`papaia.audit/1` row without content and one line in the conversation; an
entry also writes its line of the person's log, the row going to the audit
outbox in the transaction of the entry (ADR 0051).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from papaia_kit.ui.formats import format_moment

from app import states
from app.api import me_reminders as mr
from app.api.state import Installation
from app.channels.web import room_of
from app.core import memory_log as ml
from app.core import reminders as rem
from app.core import triggers
from app.core.clock import ClockError, describe, to_utc
from app.core.delivery import Ref, parse_refs
from app.core.reminder_intents import CREATE, LIST, ReminderAction
from app.errors import message
from app.i18n.catalog import translate
from app.routers.ui_settings import _csrf_ok, _lang

KINDS = ("memory", "reminder")
MEMORY_FIELDS = frozenset({"csrf", "text"})
REMINDER_FIELDS = frozenset({"csrf", "text", "date", "time", "repeat", "card"})
REMINDER_NEEDED = frozenset({"csrf", "text", "date", "time"})
MOVE_FIELDS = frozenset({"csrf", "id", "version", "due"})
DISCARD_FIELDS = frozenset({"csrf"})
# Cards of the model's wishes about reminders, as lines of the conversation (ADR 0062).
CARD_PROPOSED = "ASSIST-REMINDER-CARD-PROPOSED"
CARD_MOVE = "ASSIST-REMINDER-CARD-MOVE"
CARD_CODES = (CARD_PROPOSED, CARD_MOVE)
CARD_LABEL = "reminder"
# Key of the line that says a form card was saved: it ends the card in every open window.
SAVED = "card-saved:"
_ID = re.compile(r"[0-9a-f]{32}")
_VERSION = re.compile(r"[1-9][0-9]{0,8}")
_STAMP = "%Y-%m-%dT%H:%M:%SZ"
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIME = re.compile(r"\d{2}:\d{2}")
_SEQ = re.compile(r"[1-9][0-9]{0,17}")
_WEEKDAYS = ("mo", "tu", "we", "th", "fr", "sa", "su")
STORED = "Remembered. You find it in My area under 'Memory'."
PLANNED = "Reminder set for {when}. You find it in My area under 'Reminders'."
MEMORY_TEXT = "Please write what Assistant should remember, in at most 2000 characters."
NOT_READ = "Assistant could not read a time in your message. Please enter date and time."
MOVED = "Reminder moved to {when}."
DISCARDED = "Discarded. Nothing was saved."


@dataclass(frozen=True)
class CardView:
    """A card under the conversation: its kind, the values shown and what went wrong."""

    kind: str
    values: dict[str, str] = field(default_factory=dict)
    error: str = ""
    note: str = ""


Show = Callable[[Request, CardView, int], Awaitable[Response]]


def empty(kind: str) -> CardView:
    if kind == "memory":
        return CardView(kind, {"text": ""})
    return CardView(kind, {"text": "", "date": "", "time": "", "repeat": "none"})


def prefilled(query: dict[str, str]) -> CardView:
    """The form of "Ändern" on a card: its values from the link, each checked, else empty."""
    card = empty("reminder")
    text = query.get("text", "")
    if text and rem.clean_text(text) == text:
        card.values["text"] = text
    if _DATE.fullmatch(query.get("date", "")):
        card.values["date"] = query["date"]
    if _TIME.fullmatch(query.get("time", "")):
        card.values["time"] = query["time"]
    if query.get("repeat", "") in triggers.FORMS:
        card.values["repeat"] = query["repeat"]
    if _SEQ.fullmatch(query.get("card", "")):
        # The card the values came from: its sources stay with the reminder (ASS-17-A5).
        card.values["card"] = query["card"]
    return card


@dataclass(frozen=True)
class ReminderCard:
    """A card of a wish of the model as the window draws it (ADR 0062): text, never markup."""

    seq: int
    at: int
    kind: str  # reminder-proposed | reminder-move
    text: str
    when: str
    values: dict[str, str]
    sender: str = "card"

    @property
    def change(self) -> str:
        """The link of "Ändern": the form of the button "Erinnerung" with the card's values."""
        return "/chat?" + urlencode({"card": "reminder", **self.values})


def card_line(code: str, data: dict[str, Any]) -> str:
    return f"{code} {CARD_LABEL} {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}"


def read_card(seq: int, at: int, code: str, raw: str, lang: str) -> ReminderCard | None:
    """The card of a line, or None when the line is none or malformed."""
    try:
        data = json.loads(raw)
        zone = ZoneInfo(str(data["zone"]))
        due = datetime.strptime(str(data["due_at"]), _STAMP).replace(tzinfo=UTC)
        text = str(data["text"])
    except (ValueError, KeyError, TypeError):
        return None
    local = due.astimezone(zone)
    when = describe(due, zone, lang)
    if code == CARD_PROPOSED:
        repeat = str(data.get("repeat", "none")).split(":", 1)[0]
        values = {
            "text": text,
            "date": f"{local:%Y-%m-%d}",
            "time": f"{local:%H:%M}",
            "repeat": repeat if repeat in triggers.FORMS else "none",
        }
        if data.get("refs"):
            # Saving names this card: the sources go with the reminder from the server's line.
            values["card"] = str(seq)
        return ReminderCard(seq, at, "reminder-proposed", text, when, values)
    if code == CARD_MOVE and _ID.fullmatch(str(data.get("id", ""))):
        values = {
            "id": str(data["id"]),
            "version": str(data.get("version", "")),
            "due": data["due_at"],
        }
        return ReminderCard(seq, at, "reminder-move", text, when, values)
    return None


async def at_limit(state: Installation, person: str) -> bool:
    """Whether the person holds the most open reminders the installation allows (ASS-13-A5)."""
    return len(await state.reminders.active(person)) >= state.reminders_max_active


def limit(state: Installation) -> dict[str, str]:
    """The value of the limit's message: the configured number, a server-side value."""
    return {"n": str(state.reminders_max_active)}


async def from_core(
    state: Installation, person: str, key: str, action: ReminderAction, cid: str = "-"
) -> None:
    """A wish of the model about the person's reminders: a card, the list or a question.

    Nothing is stored and nothing is changed here; the moment is the time
    reader's in the zone of the installation (F-ASS-12). The line carries the
    send's key, so a repeat of the send shows nothing twice. At the limit of
    open reminders a wish to create one shows the limit's message, never a
    card (F-ASS-06 case 7).
    """
    zone, now, lang = ZoneInfo(state.zone), state.clock(), action.lang
    line: str
    sender = "assistant"
    if action.kind == CREATE and await at_limit(state, person):
        sender = "error"
        line = states.line_body(states.REMINDER_LIMIT, cid, limit(state))
    elif action.kind == CREATE:
        got = rem.propose(
            action.text, action.when, now=now, zone=zone, recurring=state.reminders_recurring
        )
        if isinstance(got, rem.Question):
            line = got.message(lang)
        else:
            sender = "card"
            data: dict[str, Any] = {
                "text": got.text,
                "due_at": rem.stamp(got.due_at),
                "zone": got.zone,
            }
            if action.refs:
                # The sources the text was written after, as ids (ASS-17-A5).
                data["refs"] = [r.to_json() for r in action.refs]
            line = card_line(CARD_PROPOSED, {**data, "repeat": got.recurrence})
    else:
        wish: dict[str, str] = {"absicht": "erinnerungen_zeigen"}
        if action.kind != LIST:
            wish = {"absicht": "erinnerung_verschieben", "ziel": action.target}
            wish["zeitausdruck"] = action.when
        answered = await rem.answer(state.reminders, person, wish, now=now, zone=zone, lang=lang)
        if isinstance(answered, rem.Listing):
            line = answered.text(lang)
        elif isinstance(answered, rem.MoveCard):
            sender = "card"
            data = {"id": answered.id, "text": answered.text, "due_at": rem.stamp(answered.due_at)}
            line = card_line(
                CARD_MOVE, {**data, "zone": answered.zone, "version": answered.version}
            )
        else:
            assert isinstance(answered, rem.Question)  # noqa: S101 - the wish is one of the two
            line = answered.message(lang)
    await state.chat.add(person, sender, line, key)  # type: ignore[arg-type]


def from_sentence(wish: triggers.Wish, *, now: datetime, zone: ZoneInfo, lang: str) -> CardView:
    """The card "Erinnerung anlegen?" of a sentence, with what the code read in it."""
    read = triggers.reminder_fields(wish, now=now, zone=zone)
    values = {"text": read.text, "date": read.date, "time": read.time, "repeat": read.repeat}
    return CardView("reminder", values, note="" if read.date else translate(NOT_READ, lang))


async def card_refs(state: Installation, person: str, seq: str) -> tuple[Ref, ...] | None:
    """The sources of the person's own card line `seq`; None when it is no such card.

    Read from the line the server keeps, never from the form: the person's
    browser cannot drop or add a source.
    """
    if not _SEQ.fullmatch(seq):
        return None
    line = next((ln for ln in await state.chat.lines(person) if ln.seq == int(seq)), None)
    if line is None or line.sender != "card":
        return None
    code, _, rest = line.text.partition(" ")
    label, _, raw = rest.partition(" ")
    if code != CARD_PROPOSED or label != CARD_LABEL:
        return None
    try:
        data = json.loads(raw)
        refs = parse_refs(data.get("refs", []) if isinstance(data, dict) else None)
    except ValueError:
        return None
    return refs


def _repeat(form: str, day: date) -> dict[str, Any]:
    if form == "weekly":
        return {"form": "weekly", "weekdays": [_WEEKDAYS[day.weekday()]]}
    if form == "monthly":
        return {"form": "monthly", "month_day": day.day}
    return {"form": form}


def _when_code(values: dict[str, str], *, now: datetime, zone: ZoneInfo) -> str:
    """Past or not read: which question the card asks about the moment."""
    try:
        local = datetime.strptime(f"{values['date']}T{values['time']}", "%Y-%m-%dT%H:%M")
        return (
            "ASSIST-REMINDER-PAST" if to_utc(local, zone, fold=0) <= now else "ASSIST-REMINDER-WHEN"
        )
    except (ValueError, ClockError):
        return "ASSIST-REMINDER-WHEN"


def _checked(values: dict[str, str], state: Installation, *, now: datetime) -> dict[str, Any] | str:
    """The checked values of the form (the checks of the personal area), or the question."""
    zone = ZoneInfo(state.zone)
    if not _DATE.fullmatch(values["date"]) or not _TIME.fullmatch(values["time"]):
        return "ASSIST-REMINDER-WHEN"
    try:
        day = date.fromisoformat(values["date"])
    except ValueError:
        return "ASSIST-REMINDER-WHEN"
    body = {
        "text": values["text"],
        "due": {"at": f"{values['date']}T{values['time']}", "tz": state.zone},
        "repeat": _repeat(values["repeat"], day),
    }
    checked, errors = mr.check(body, now=now, create=True, recurring=state.reminders_recurring)
    pointers = {e["pointer"] for e in errors}
    if "/text" in pointers:
        return "ASSIST-REMINDER-TEXT"
    if errors and pointers <= {"/repeat"}:
        return "ASSIST-REMINDER-REPEAT"
    if errors:
        return _when_code(values, now=now, zone=zone)
    return checked


def register(app: FastAPI, state: Installation, show: Show) -> None:  # noqa: PLR0915
    def audit(request: Request, operation: str, object_ref: dict[str, str]) -> None:
        caller = request.state.caller
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=request.state.correlation_id,
            client=caller.azp,
            operation=operation,
            effect="write",
            object_ref=object_ref,
        )

    async def saved_line(person: str, text: str) -> None:
        await state.chat.add(person, "assistant", text, SAVED + uuid.uuid4().hex)

    async def error(request: Request, code: str, params: dict[str, str] | None = None) -> None:
        """A message of pattern 8 in the person's conversation: code, reference and values."""
        body = states.line_body(code, request.state.correlation_id, params)
        await state.chat.add(request.state.caller.subject, "error", body, uuid.uuid4().hex)

    async def memory_post(request: Request) -> Response:
        """The button "Merken" (F-ASS-09): the person's text, no model; label "Nur für Sie"."""
        request.scope["route_name"] = "page_chat_memory"
        form: dict[str, Any] = dict(await request.form())
        if not _csrf_ok(request, form):
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        if set(form) != MEMORY_FIELDS or not isinstance(form["text"], str):
            # The person is the one signed in; the form names nothing else.
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        lang, person, text = _lang(request), request.state.caller.subject, form["text"]
        caller = request.state.caller
        created = ml.by_person(
            ml.CREATED,
            sub=caller.subject,
            azp=caller.azp,
            correlation_id=request.state.correlation_id,
            at=state.clock().timestamp(),
            name="memory_create",
        )
        code, eid = await state.write_memory(
            person, text.strip(), origin_room=room_of(person), written=created
        )
        if eid is None:
            shown = (
                translate(MEMORY_TEXT, lang)
                if code == "ASSIST-API-INVALID"
                else message(code, lang)
            )
            status = 409 if code == "ASSIST-MEMORY-OFF" else 422
            return await show(request, CardView("memory", {"text": text}, shown), status)
        if state.shared is None:
            # Without assist-db the row goes to the service's audit log (stand-in).
            state.audit(created.completed(entry=str(eid)).event)
        await saved_line(person, translate(STORED, lang))
        return RedirectResponse("/chat", 303)

    async def reminder_post(request: Request) -> Response:
        """The button "Erinnerung" (F-ASS-12): text, date, time and repetition, no model."""
        request.scope["route_name"] = "page_chat_reminder"
        form: dict[str, Any] = dict(await request.form())
        if not _csrf_ok(request, form):
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        names = set(form)
        if not REMINDER_NEEDED <= names <= REMINDER_FIELDS or not all(
            isinstance(v, str) for v in form.values()
        ):
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        values = {k: str(form.get(k, "")) for k in ("text", "date", "time")}
        values["repeat"] = str(form.get("repeat", "none"))
        if "card" in form:
            values["card"] = str(form["card"])
        if values["repeat"] not in triggers.FORMS:
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        lang, person = _lang(request), request.state.caller.subject
        refs = await card_refs(state, person, values["card"]) if "card" in values else ()
        if refs is None:
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        checked = _checked(values, state, now=state.clock())
        if isinstance(checked, str):
            return await show(request, CardView("reminder", values, message(checked, lang)), 422)
        moment, tz = checked["due"]
        try:
            saved = await state.reminders.create(
                person,
                checked["text"],
                moment,
                tz,
                max_active=state.reminders_max_active,
                recurrence=checked["repeat"],
                refs=refs,
                label=rem.TEXT_SOURCE if refs else rem.TEXT_PERSONAL,
            )
        except rem.ReminderError:
            # ASS-13-A5: the limit of open reminders; nothing was saved. The card
            # keeps the typed values, the conversation the message (F-ASS-06 case 7).
            await error(request, states.REMINDER_LIMIT, limit(state))
            return await show(request, CardView("reminder", values), 409)
        audit(request, "reminder_create", {"type": "reminder", "id": saved.id})
        when = format_moment(saved.due_at, kind="reminder", lang=lang, time_zone=saved.tz).text
        await saved_line(person, translate(PLANNED, lang).format(when=when))
        if await state.delivery.mail_missing(person):
            # Mail is her channel, but there is no mail exit: it comes in the chat
            # (ASS-16-A6), and she is told so (F-ASS-06 case 6).
            await error(request, states.MAIL_NOT_SET_UP)
        return RedirectResponse("/chat", 303)

    app.add_api_route("/chat/memory", memory_post, methods=["POST"], include_in_schema=False)
    app.add_api_route("/chat/reminders", reminder_post, methods=["POST"], include_in_schema=False)
    _register_intents(app, state)


def _register_intents(app: FastAPI, state: Installation) -> None:
    """The buttons of the cards of the model's wishes (ADR 0062)."""

    async def said(person: str, text: str) -> None:
        await state.chat.add(person, "assistant", text, uuid.uuid4().hex)

    async def move_post(request: Request) -> Response:
        """The button "Verschieben" of the confirmation card (ASS-18-A5): the card's moment."""
        request.scope["route_name"] = "page_chat_reminder_move"
        form: dict[str, Any] = dict(await request.form())
        if not _csrf_ok(request, form):
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        if set(form) != MOVE_FIELDS or not all(isinstance(v, str) for v in form.values()):
            # The person is the one signed in; the form names nothing else.
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        if not _ID.fullmatch(form["id"]) or not _VERSION.fullmatch(form["version"]):
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        try:
            due_at = datetime.strptime(form["due"], _STAMP).replace(tzinfo=UTC)
        except ValueError:
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        lang, person = _lang(request), request.state.caller.subject
        try:
            # Only a reminder of the signed-in person, only in the version the card read.
            moved = await rem.act(
                state.reminders,
                person,
                form["id"],
                "postpone",
                version=int(form["version"]),
                now=state.clock(),
                due_at=due_at,
                keep_days=state.reminders_keep_days,
            )
        except rem.ReminderError as exc:
            await said(person, message(exc.code, lang))
            return RedirectResponse("/chat", 303)
        caller = request.state.caller
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=request.state.correlation_id,
            client=caller.azp,
            operation="reminder_postpone",
            effect="write",
            object_ref={"type": "reminder", "id": moved.id},
        )
        when = format_moment(moved.due_at, kind="reminder", lang=lang, time_zone=moved.tz).text
        await said(person, translate(MOVED, lang).format(when=when))
        return RedirectResponse("/chat", 303)

    async def discard_post(request: Request) -> Response:
        """The button "Verwerfen" on a card: nothing is stored, and the card's buttons end."""
        request.scope["route_name"] = "page_chat_reminder_discard"
        form: dict[str, Any] = dict(await request.form())
        if not _csrf_ok(request, form):
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        if set(form) != DISCARD_FIELDS:
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        await said(request.state.caller.subject, translate(DISCARDED, _lang(request)))
        return RedirectResponse("/chat", 303)

    app.add_api_route("/chat/reminders/move", move_post, methods=["POST"], include_in_schema=False)
    app.add_api_route(
        "/chat/reminders/discard", discard_post, methods=["POST"], include_in_schema=False
    )
