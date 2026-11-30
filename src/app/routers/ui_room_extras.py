"""Room memory and room reminders on the room page and the module API (F-ASS-21, F-ASS-16).

Every route checks membership on the server: whoever is no member gets the
same 404 as for a room that does not exist (ASS-26-A2). Pages take forms with
their form token and refuse unknown fields; the module API only reads. Every
write produces one `papaia.audit/1` row with the room id and the correlation
id, never the text of an entry or reminder.

A wish of the conversation for the room (ASS-26-A1, ASS-27-A1) arrives as a
send of the core with an action. It is carried out as the person who asked,
through the same rules as the forms, only while the round of her question
holds (members unchanged, she still a member); the room gets one line saying
what was done. Its time is read by the time reader, never taken from the model.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.api.state import Installation
from app.core.clock import describe
from app.core.group_rooms import GroupRooms, RoomError
from app.core.reminders import stamp
from app.core.room_intents import MEMORY, RoomAction
from app.core.room_memory import RoomMemory, ShownEntry
from app.core.room_reminders import RoomReminder, RoomReminders, hex_id
from app.core.when import resolve
from app.errors import message
from app.i18n.catalog import translate

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIME = re.compile(r"\d{2}:\d{2}")
_ID = re.compile(r"[0-9a-f]{32}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SEQ = re.compile(r"[0-9]{1,18}")
_VERSION = re.compile(r"[0-9]{1,9}")
STATUS = {
    "ASSIST-ROOM-UNKNOWN": 404,
    "ASSIST-ROOM-MEMORY-UNKNOWN": 404,
    "ASSIST-ROOM-REMINDER-UNKNOWN": 404,
    "ASSIST-ROOM-MEMORY-CHANGED": 409,
    "ASSIST-ROOM-MEMORY-FULL": 409,
    "ASSIST-ROOM-REMINDER-FULL": 409,
    "ASSIST-ROOM-MEMORY-LOCKED": 403,
}
NO_STORE = {"Cache-Control": "no-store"}
# Lines of the room after a wish of the conversation; English source, German in the catalogue.
KEPT = "Kept for the room: {text}"
KEPT_LOCKED = (
    "Kept for the room. The entry refers to a source; whoever may not open it sees the entry"
    " locked."
)
NOT_KEPT = "Nothing was kept for the room: {reason}"
PLANNED = "Room reminder set for {when}: {text}"
NOT_PLANNED = "The room reminder was not set: {reason}"
# The client named in the audit row of a wish: the person acted through her assistant.
CORE = "assist-core"

Form = Callable[[Request, set[str]], Awaitable[dict[str, str] | Response]]
Refused = Callable[[Request, str], Response]
Audit = Callable[[Request, str, str, str], None]


def entry_json(e: ShownEntry) -> dict[str, Any]:
    return {
        "id": e.id,
        "label": e.label,
        "text": e.text,
        "locked": e.locked,
        "created_by": e.created_by,
        "created_at": e.created_at,
        "origin_seq": e.origin_seq,
        "changed_by": e.changed_by,
        "changed_at": e.changed_at,
        "version": e.version,
        "rights": e.rights,
        "sources": [r.to_json() for r in e.sources],
    }


def reminder_json(r: RoomReminder) -> dict[str, Any]:
    return {
        "id": r.id,
        "text": r.text,
        "due_at": stamp(r.due_at),
        "tz": r.tz,
        "state": r.state,
        "created_by": r.created_by,
        "changed_by": r.changed_by,
    }


def due_at(values: dict[str, str], zone: str) -> datetime | None:
    """Date and time of the form in the installation's zone; None when malformed."""
    if not _DATE.fullmatch(values.get("date", "")) or not _TIME.fullmatch(values.get("time", "")):
        return None
    try:
        day, at = date.fromisoformat(values["date"]), time.fromisoformat(values["time"])
    except ValueError:
        return None
    return datetime.combine(day, at, tzinfo=ZoneInfo(zone))


def register(  # noqa: C901, PLR0915 - the routes of one room feature
    app: FastAPI, state: Installation, *, form_of: Form, refused: Refused, audit: Audit
) -> None:
    def memory() -> RoomMemory:
        if not isinstance(state.room_memory, RoomMemory):
            raise RoomError("ASSIST-ROOM-UNKNOWN")
        return state.room_memory

    def reminders() -> RoomReminders:
        if not isinstance(state.room_reminders, RoomReminders):
            raise RoomError("ASSIST-ROOM-UNKNOWN")
        return state.room_reminders

    def answer(request: Request, exc: RoomError) -> Response:
        if exc.code in STATUS:
            body = refused(request, exc.code)
            body.status_code = STATUS[exc.code]
            return body
        return refused(request, exc.code)

    def back(rid: str, anchor: str) -> Response:
        return RedirectResponse(f"/rooms/{rid}#{anchor}", 303)

    async def memory_add(request: Request) -> Response:
        request.scope["route_name"] = "page_room_memory_add"
        rid = request.path_params["room_id"]
        form = await form_of(request, {"text", "origin"})
        if isinstance(form, Response):
            return form
        origin = form.get("origin", "") or "0"
        if not _SEQ.fullmatch(origin):
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        try:
            entry = await memory().remember(
                rid, request.state.caller.subject, form.get("text", ""), origin_seq=int(origin)
            )
        except RoomError as exc:
            return answer(request, exc)
        audit(request, "room_memory_create", "write", rid)
        return back(rid, f"e-{entry.id}")

    async def memory_change(request: Request) -> Response:
        request.scope["route_name"] = "page_room_memory_change"
        rid, eid = request.path_params["room_id"], request.path_params["entry_id"]
        form = await form_of(request, {"text", "version"})
        if isinstance(form, Response):
            return form
        if not _ID.fullmatch(eid) or not _VERSION.fullmatch(form.get("version", "")):
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        try:
            await memory().change(
                rid,
                request.state.caller.subject,
                eid,
                form.get("text", ""),
                int(form["version"]),
            )
        except RoomError as exc:
            return answer(request, exc)
        audit(request, "room_memory_change", "write", rid)
        return back(rid, f"e-{eid}")

    async def memory_delete(request: Request) -> Response:
        request.scope["route_name"] = "page_room_memory_delete"
        rid, eid = request.path_params["room_id"], request.path_params["entry_id"]
        form = await form_of(request, set())
        if isinstance(form, Response):
            return form
        if not _ID.fullmatch(eid):
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        try:
            await memory().forget(rid, request.state.caller.subject, eid)
        except RoomError as exc:
            return answer(request, exc)
        audit(request, "room_memory_delete", "delete", rid)
        return back(rid, "as-room-memory")

    async def reminder_add(request: Request) -> Response:
        request.scope["route_name"] = "page_room_reminder_add"
        rid = request.path_params["room_id"]
        form = await form_of(request, {"text", "date", "time"})
        if isinstance(form, Response):
            return form
        moment = due_at(form, state.zone)
        if moment is None:
            return refused(request, "ASSIST-ROOM-REMINDER-TIME")
        try:
            r = await reminders().plan(
                rid, request.state.caller.subject, form.get("text", ""), moment, tz=state.zone
            )
        except RoomError as exc:
            return answer(request, exc)
        audit(request, "room_reminder_create", "write", rid)
        return back(rid, f"r-{r.id}")

    async def reminder_cancel(request: Request) -> Response:
        request.scope["route_name"] = "page_room_reminder_cancel"
        rid, given = request.path_params["room_id"], request.path_params["reminder_id"]
        form = await form_of(request, set())
        if isinstance(form, Response):
            return form
        # 32 hex characters, or the canonical form with dashes: one reminder either way.
        reminder_id = hex_id(given) if _ID.fullmatch(given) or _UUID.fullmatch(given) else None
        if reminder_id is None:
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        try:
            await reminders().cancel(rid, request.state.caller.subject, reminder_id)
        except RoomError as exc:
            return answer(request, exc)
        audit(request, "room_reminder_cancel", "write", rid)
        return back(rid, f"r-{reminder_id}")

    async def api_memory(request: Request) -> Response:
        request.scope["route_name"] = "api_room_memory"
        try:
            found = await memory().view(
                request.path_params["room_id"], request.state.caller.subject
            )
        except RoomError as exc:
            return answer(request, exc)
        return JSONResponse({"entries": [entry_json(e) for e in found]}, headers=NO_STORE)

    async def api_reminders(request: Request) -> Response:
        request.scope["route_name"] = "api_room_reminders"
        try:
            found = await reminders().listing(
                request.path_params["room_id"], request.state.caller.subject
            )
        except RoomError as exc:
            return answer(request, exc)
        return JSONResponse({"reminders": [reminder_json(r) for r in found]}, headers=NO_STORE)

    async def acted(room_id: str, key: str, action: RoomAction, cid: str) -> None:
        """A wish of the core for the room: as the asker, while her round holds."""
        if not isinstance(state.rooms, GroupRooms):
            return
        ask = await state.rooms.current(room_id, key)
        if ask is None:
            return  # no such question, the members changed, or the asker left
        # One id per question and kind: a repeat of the wish keeps one row.
        same = hashlib.sha256(f"{ask.id}|{action.kind}".encode()).hexdigest()[:32]
        lang = reminders().lang if isinstance(state.room_reminders, RoomReminders) else "de"
        try:
            if action.kind == MEMORY:
                await memory().remember(
                    room_id,
                    ask.asker,
                    action.text,
                    origin_seq=ask.line,
                    refs=action.refs,
                    entry_id=same,
                )
                # The text of an entry with a source is not repeated in the room line.
                line = (
                    translate(KEPT_LOCKED, lang)
                    if action.refs
                    else translate(KEPT, lang).format(text=action.text)
                )
                operation = "room_memory_create"
            else:
                zone = ZoneInfo(state.zone)
                moment = resolve(action.when, now=state.clock(), zone=zone)
                if moment is None:
                    raise RoomError("ASSIST-ROOM-REMINDER-WHEN")
                r = await reminders().plan(
                    room_id,
                    ask.asker,
                    action.text,
                    moment,
                    tz=state.zone,
                    refs=action.refs,
                    rid=same,
                )
                when = describe(r.due_at, zone, lang)
                line = translate(PLANNED, lang).format(when=when, text=r.text)
                operation = "room_reminder_create"
        except RoomError as exc:
            if exc.code == "ASSIST-ROOM-UNKNOWN":
                return  # she left meanwhile: nothing in the room for her wish
            failed = NOT_KEPT if action.kind == MEMORY else NOT_PLANNED
            line = translate(failed, lang).format(reason=message(exc.code, lang))
            operation = ""
        if operation:
            state.audit.person_operation(
                sub=ask.asker,
                correlation_id=cid,
                client=CORE,
                operation=operation,
                effect="write",
                object_ref={"type": "room", "id": room_id},
            )
        await state.rooms.release(room_id, key, line)

    state.room_act = acted

    for path, handler, methods in (
        ("/rooms/{room_id}/memory", memory_add, ["POST"]),
        ("/rooms/{room_id}/memory/{entry_id}", memory_change, ["POST"]),
        ("/rooms/{room_id}/memory/{entry_id}/delete", memory_delete, ["POST"]),
        ("/rooms/{room_id}/reminders", reminder_add, ["POST"]),
        ("/rooms/{room_id}/reminders/{reminder_id}/cancel", reminder_cancel, ["POST"]),
        ("/api/v1/me/rooms/{room_id}/memory", api_memory, ["GET"]),
        ("/api/v1/me/rooms/{room_id}/reminders", api_reminders, ["GET"]),
    ):
        app.add_api_route(path, handler, methods=methods, include_in_schema=False)
