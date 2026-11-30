"""Group rooms in the chat window: pages, module API and the room's channel (F-ASS-17…F-ASS-22).

Pages sign in with the session and take forms with their form token; the
module API under `/api/v1/me/rooms` only reads. Whoever is no member gets the
same 404 as for a room that does not exist, on every route (ASS-21-A3). Every
write produces one `papaia.audit/1` row without room name, text or member names.

A question to the assistant is the asker's line plus a waiting question with
the members of the moment; the event goes to assist-core like any group room
of a chat bridge (`room:<id>`, the members as person ids). The core's answer
comes back over `/channel/send`; it is kept only under the room lock with the
members unchanged, else the question goes to the core again (ASS-23-A1).

The note on withheld content is drawn for its asker alone; its button asks
the question again in her own conversation (F-ASS-20, ADR 0057). "What did I
miss?" shows a summary with evidence to the person who asked for it and is
stored nowhere (F-ASS-22).
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from papaia_kit.ui.formats import format_moment
from papaia_kit.ui.shell import ASSET_ROOT

from app.api.state import Installation
from app.channels.codec import ROOM_MEMORY_MAX, DirectRoom, EventPerson, encode_event
from app.channels.contract import ChannelEvent
from app.channels.disclosure import display_name
from app.channels.web import CHANNEL, SOURCE, room_of
from app.core.delivery import Ref
from app.core.group_rooms import (
    ABOUT,
    CATCH_UP_DOWN,
    CATCH_UP_EMPTY,
    CATCH_UP_NONE,
    HUMAN_LINES,
    NOTICE_BUTTON,
    NOTICE_LABEL,
    PRIVATE_QUESTION,
    USED_PERSONAL,
    USED_ROOM,
    Ask,
    CatchUp,
    CatchUpError,
    CatchUpLimit,
    GroupRooms,
    Released,
    Room,
    RoomError,
    Shown,
    channel_room,
)
from app.core.memory import LearningMode, SourceRef
from app.core.memory_select import room_entries
from app.core.platform_tools import ToolError
from app.core.room_memory import LABEL, LOCKED, RoomMemory
from app.core.stops import StopTarget
from app.errors import message
from app.i18n.catalog import translate
from app.routers import ui_room_extras
from app.routers.chrome import chrome
from app.routers.ui_chat import STOP_ACTION, _stopped
from app.routers.ui_settings import ENV, _csrf_ok, _lang
from app.states import CORE_DOWN, STOPPED, line_body

FRAGMENT = "X-Assist-Fragment"
POLL_S = 3  # the room's lines are asked for again without reloading (ASS-21-A1)
STATUS = {
    "ASSIST-ROOM-UNKNOWN": 404,
    "ASSIST-ROOM-MANAGER": 403,
    "ASSIST-ROOM-BUSY": 429,
    "ASSIST-ROOM-CATCHUP-BUSY": 429,
}
# The key of one press of the note's button, drawn into its form (F-ASS-20 `pk_idem`).
IDEM = re.compile(r"^[0-9a-f]{32}$")
NO_STORE = {"Cache-Control": "no-store"}
# The kit's symbols for the lock of the note (F-ASS-20).
ICONS = {"sprite": f"{ASSET_ROOT}/icons/sprite.svg"}


def _refused(request: Request, code: str) -> JSONResponse:
    status = STATUS.get(code, 422)
    body = {"code": code, "message": message(code, _lang(request))}
    return JSONResponse(body, status, headers=NO_STORE)


def _line_json(s: Shown) -> dict[str, Any]:
    return {
        "seq": s.seq,
        "sender": s.sender,
        "author": s.author,
        "text": s.text,
        "at": s.at,
        "asked_by": s.asked_by,
        "placeholder": s.placeholder,
        "memory_used": list(s.used),
    }


def _room_json(room: Room) -> dict[str, Any]:
    return {"id": room.id, "name": room.name, "created_at": room.created_at}


def _members_json(room: Room) -> list[dict[str, Any]]:
    return [
        {"person": m.person, "name": m.name, "manager": m.manager, "joined_at": m.joined_at}
        for m in room.members
    ]


def private_key(person: str, room_id: str, seq: int, idem: str) -> str:
    """The chat line's key of one press: a repeat of it is dropped (NF-09).

    Bound to the person, so a key taken from another page cannot block hers.
    """
    raw = f"room-private\x00{person}\x00{room_id}\x00{seq}\x00{idem}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def register(app: FastAPI, state: Installation) -> None:  # noqa: C901, PLR0915
    limit = CatchUpLimit()

    def rooms() -> GroupRooms:
        if not isinstance(state.rooms, GroupRooms):
            raise RoomError("ASSIST-ROOM-UNKNOWN")
        return state.rooms

    def audit(request: Request, operation: str, effect: str, room_id: str) -> None:
        caller = request.state.caller
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=request.state.correlation_id,
            client=caller.azp,
            operation=operation,
            effect=effect,
            object_ref={"type": "room", "id": room_id},
        )

    async def form_of(request: Request, fields: set[str]) -> dict[str, str] | Response:
        form: dict[str, Any] = dict(await request.form())
        if not _csrf_ok(request, form):
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        if not set(form) <= fields | {"csrf"} or not all(isinstance(v, str) for v in form.values()):
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        return {k: str(v) for k, v in form.items()}

    async def lines_view(request: Request, room: Room, since: int = 0) -> dict[str, Any]:
        me = request.state.caller.subject
        lang = _lang(request)
        found = await rooms().view(room.id, me)
        names = {m.person: m.name or m.person for m in room.members}
        tr: Callable[[str], str] = lambda t: translate(t, lang)  # noqa: E731
        return {
            "_": tr,
            "pk_lang": lang,
            "room": room,
            "lines": found,
            "names": names,
            # The marked name of every channel (FA-05, DS-01).
            "assistant_name": display_name("Assistant", lang, channel="web"),
            # A note comes under its answer later: the count of lines changes too.
            "mark": f"{found[-1].seq if found else 0}-{len(found)}-{len(room.members)}",
            "every": POLL_S,
            "notice_label": NOTICE_LABEL,
            "notice_button": NOTICE_BUTTON,
            "csrf": request.cookies.get("assist_csrf", ""),
            # A new key with every drawing: a double submit or reload repeats it.
            "idem": uuid.uuid4().hex,
            "pk": ICONS,
            # Where "Unread" starts on the page; 0: no mark (F-ASS-22).
            "since": since,
        }

    async def extras_view(request: Request, room: Room) -> dict[str, Any]:
        """Room memory and room reminders of the page; each checks membership again."""
        me, lang = request.state.caller.subject, _lang(request)
        entries = await state.room_memory.view(room.id, me) if state.room_memory else None
        planned = await state.room_reminders.listing(room.id, me) if state.room_reminders else None
        zone = ZoneInfo(state.zone)
        return {
            "entries": entries,
            "label_text": translate(LABEL, lang).replace("{name}", room.name),
            "locked_text": LOCKED,
            "reminders": planned,
            "when": lambda r: (
                format_moment(r.due_at, kind="reminder", lang=lang, time_zone=r.tz).text
            ),
            "at": lambda epoch: (
                format_moment(
                    datetime.fromtimestamp(epoch, UTC), kind="log", lang=lang, time_zone=state.zone
                ).text
            ),
            "today": state.clock().astimezone(zone).date().isoformat(),
        }

    # -- pages ---------------------------------------------------------------------

    async def list_page(request: Request) -> Response:
        request.scope["route_name"] = "page_rooms"
        lang = _lang(request)
        mine = await rooms().rooms_of(request.state.caller.subject) if state.rooms else []
        html = ENV.get_template("rooms.html").render(
            _=lambda t: translate(t, lang),
            rooms=mine,
            about=ABOUT,
            csrf=request.cookies.get("assist_csrf", ""),
            **chrome(request, state, "rooms"),
        )
        return HTMLResponse(html, headers=NO_STORE)

    async def create(request: Request) -> Response:
        request.scope["route_name"] = "page_rooms_create"
        form = await form_of(request, {"name"})
        if isinstance(form, Response):
            return form
        caller = request.state.caller
        try:
            room = await rooms().create(
                caller.subject, caller.name or caller.subject, form.get("name", "")
            )
        except RoomError as exc:
            return _refused(request, exc.code)
        audit(request, "room_create", "write", room.id)
        return RedirectResponse(f"/rooms/{room.id}", 303)

    async def render_room(
        request: Request, room: Room, since: int, summary: dict[str, Any] | None = None
    ) -> Response:
        values = await lines_view(request, room, since)
        me = room.member(request.state.caller.subject)
        # The frame's context replaces the symbols-only `pk` of the redrawn lines.
        values |= chrome(request, state, "rooms", under="/rooms")
        extras = await extras_view(request, room)
        html = ENV.get_template("room.html").render(
            **values,
            **extras,
            about=ABOUT,
            human_lines=HUMAN_LINES,
            manager=bool(me and me.manager),
            me=request.state.caller.subject,
            catch_up=state.catch_up is not None,
            summary=summary,
            # The dialog step of one entry (change or delete); only an id of a shown
            # entry opens one, anything else is ignored.
            change=request.query_params.get("change", ""),
            delete=request.query_params.get("delete", ""),
        )
        return HTMLResponse(html, headers=NO_STORE)

    async def room_page(request: Request) -> Response:
        request.scope["route_name"] = "page_room"
        me = request.state.caller.subject
        try:
            room = await rooms().visible(request.path_params["room_id"], me)
            since = await rooms().opened(room.id, me)
        except RoomError as exc:
            return _refused(request, exc.code)
        return await render_room(request, room, since)

    async def room_lines(request: Request) -> Response:
        request.scope["route_name"] = "page_room_lines"
        try:
            room = await rooms().visible(
                request.path_params["room_id"], request.state.caller.subject
            )
            values = await lines_view(request, room)
            await rooms().seen(room.id, request.state.caller.subject)
        except RoomError as exc:
            return _refused(request, exc.code)
        if request.query_params.get("have") == values["mark"]:
            return Response(status_code=204)
        return HTMLResponse(ENV.get_template("room_lines.html").render(**values), headers=NO_STORE)

    async def post(request: Request) -> Response:
        request.scope["route_name"] = "page_room_post"
        rid = request.path_params["room_id"]
        form = await form_of(request, {"text", "ask"})
        if isinstance(form, Response):
            return form
        me = request.state.caller.subject
        key = uuid.uuid4().hex
        try:
            if form.get("ask") == "1":
                ask = await rooms().ask(rid, me, form.get("text", ""), key)
                audit(request, "room_message", "write", rid)
                await deliver(ask, form.get("text", "").strip(), request.state.caller.roles)
            else:
                await rooms().say(rid, me, form.get("text", ""), key)
                audit(request, "room_message", "write", rid)
            room = await rooms().visible(rid, me)
        except RoomError as exc:
            return _refused(request, exc.code)
        if request.headers.get(FRAGMENT) == "lines":
            values = await lines_view(request, room)
            return HTMLResponse(ENV.get_template("room_lines.html").render(**values))
        return RedirectResponse(f"/rooms/{rid}", 303)

    async def add_member(request: Request) -> Response:
        request.scope["route_name"] = "page_room_member_add"
        rid = request.path_params["room_id"]
        form = await form_of(request, {"q"})
        if isinstance(form, Response):
            return form
        me = request.state.caller.subject
        try:
            await rooms().visible(rid, me)  # who is no member learns nothing, not even a lookup
            if state.people is None:
                raise RoomError("ASSIST-ROOM-LOOKUP")
            try:
                found = await state.people.people_lookup(me, form.get("q", ""))
            except ToolError as exc:
                raise RoomError(exc.code) from None
            if not found:
                raise RoomError("ASSIST-ROOM-NOBODY")
            if len(found) > 1:
                raise RoomError("ASSIST-ROOM-AMBIGUOUS")
            await rooms().add(rid, me, found[0]["sub"], found[0]["display_name"])
        except RoomError as exc:
            return _refused(request, exc.code)
        audit(request, "room_member_add", "write", rid)
        return RedirectResponse(f"/rooms/{rid}", 303)

    async def remove_member(request: Request) -> Response:
        request.scope["route_name"] = "page_room_member_remove"
        rid, person = request.path_params["room_id"], request.path_params["person"]
        form = await form_of(request, set())
        if isinstance(form, Response):
            return form
        try:
            await rooms().remove(rid, request.state.caller.subject, person)
        except RoomError as exc:
            return _refused(request, exc.code)
        audit(request, "room_member_remove", "delete", rid)
        return RedirectResponse(f"/rooms/{rid}", 303)

    async def leave(request: Request) -> Response:
        request.scope["route_name"] = "page_room_leave"
        rid = request.path_params["room_id"]
        form = await form_of(request, set())
        if isinstance(form, Response):
            return form
        me = request.state.caller.subject
        try:
            await rooms().remove(rid, me, me)
        except RoomError as exc:
            return _refused(request, exc.code)
        audit(request, "room_leave", "delete", rid)
        return RedirectResponse("/rooms", 303)

    async def private_answer(request: Request) -> Response:
        """The full answer for the asker alone, asked anew in her own conversation (F-ASS-20).

        Only the asker of the question under whose answer her note stands gets
        here; everyone else gets the 404 of a room that does not exist. Nothing
        of the room's withheld hits is copied: the core answers again with her
        rights alone. Nothing appears in the room.
        """
        request.scope["route_name"] = "page_room_private_answer"
        rid, raw = request.path_params["room_id"], request.path_params["seq"]
        form = await form_of(request, {"idem"})
        if isinstance(form, Response):
            return form
        idem = form.get("idem", "")
        if not IDEM.fullmatch(idem):
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        me = request.state.caller.subject
        try:
            if not raw.isascii() or not raw.isdigit() or len(raw) > 18:  # noqa: PLR2004
                raise RoomError("ASSIST-ROOM-UNKNOWN")
            room, asked = await rooms().private_question(rid, me, int(raw))
        except RoomError as exc:
            return _refused(request, exc.code)
        lang = _lang(request)
        text = translate(PRIVATE_QUESTION, lang).format(room=room.name, question=asked.text)
        key = private_key(me, rid, int(raw), idem)
        back = f"/chat?from=assistant:room:{rid}&m={asked.seq}"
        if await state.chat.add(me, "person", text, key) is None:
            # The same press again: the question is already in her conversation.
            return RedirectResponse(back, 303)
        audit(request, "room_private_answer", "write", rid)
        cid = request.state.correlation_id
        if await _stopped(state, me):
            await state.chat.add(me, "error", line_body(STOPPED, cid), uuid.uuid4().hex)
            return RedirectResponse(back, 303)
        direct = room_of(me)
        members = (me, state.assistant_account)
        event = encode_event(
            ChannelEvent(CHANNEL, direct, me, me, "message", key, text, direct=True),
            source=SOURCE,
            members=members,
            dm=DirectRoom(direct, members),
            person=EventPerson.signed_in(me, request.state.caller.roles),
        )
        if state.core is None or not await state.core.deliver(event):
            await state.chat.add(me, "error", line_body(CORE_DOWN, cid), uuid.uuid4().hex)
        else:
            await state.chat.set_waiting(me, on=True)
        return RedirectResponse(back, 303)

    async def catch_up(request: Request) -> Response:
        """ "What did I miss?": statements with evidence, for the person alone (F-ASS-22)."""
        request.scope["route_name"] = "page_room_catch_up"
        rid = request.path_params["room_id"]
        form = await form_of(request, set())
        if isinstance(form, Response):
            return form
        me, lang = request.state.caller.subject, _lang(request)
        try:
            room = await rooms().visible(rid, me)
            since = await rooms().since(rid, me)
        except RoomError as exc:
            return _refused(request, exc.code)
        if not limit.take(me, rid):
            return _refused(request, "ASSIST-ROOM-CATCHUP-BUSY")
        port = state.catch_up

        async def summarize(lines: list[dict[str, str]]) -> object:
            if port is None:
                raise CatchUpError("ASSIST-ROOM-CATCHUP-DOWN")
            return await port(lines, lang)

        try:
            out: CatchUp | None = await rooms().catch_up(rid, me, summarize)
        except CatchUpError:
            out = None
        except RoomError as exc:
            return _refused(request, exc.code)
        # Lines went to the model and the read mark moved: one row, no content.
        audit(request, "room_catch_up", "write", rid)
        summary: dict[str, Any]
        if out is None:
            summary = {"error": CATCH_UP_DOWN, "statements": ()}
        elif not out.lines:
            summary = {"info": CATCH_UP_EMPTY, "statements": ()}
        elif not out.statements:
            summary = {"info": CATCH_UP_NONE, "statements": ()}
        else:
            summary = {"statements": out.statements}
        return await render_room(request, room, since, summary)

    # -- module API (reads only) ---------------------------------------------------

    async def api_rooms(request: Request) -> Response:
        request.scope["route_name"] = "api_rooms"
        mine = await rooms().rooms_of(request.state.caller.subject) if state.rooms else []
        return JSONResponse({"rooms": [_room_json(r) for r in mine]}, headers=NO_STORE)

    async def api_room(request: Request) -> Response:
        request.scope["route_name"] = "api_room"
        try:
            room = await rooms().visible(
                request.path_params["room_id"], request.state.caller.subject
            )
        except RoomError as exc:
            return _refused(request, exc.code)
        return JSONResponse(
            {**_room_json(room), "about": translate(ABOUT, _lang(request))}, headers=NO_STORE
        )

    async def api_lines(request: Request) -> Response:
        request.scope["route_name"] = "api_room_lines"
        me = request.state.caller.subject
        try:
            found = await rooms().view(request.path_params["room_id"], me)
        except RoomError as exc:
            return _refused(request, exc.code)
        lang = _lang(request)
        out = [
            _line_json(s)
            | ({"text": translate(s.text, lang)} if s.placeholder or s.sender == "notice" else {})
            for s in found
        ]
        return JSONResponse({"lines": out}, headers=NO_STORE)

    async def api_members(request: Request) -> Response:
        request.scope["route_name"] = "api_room_members"
        try:
            room = await rooms().visible(
                request.path_params["room_id"], request.state.caller.subject
            )
        except RoomError as exc:
            return _refused(request, exc.code)
        return JSONResponse({"members": _members_json(room)}, headers=NO_STORE)

    # -- the room's channel: the question to the core and its answer ---------------

    async def deliver(ask: Ask, text: str, roles: frozenset[str] = frozenset()) -> None:
        """The question as a conversation event of a group room (ADR 0036).

        Under an emergency stop or the platform halt nothing goes to the core
        (F-ASS-29); the question stays a line of the room. `roles` are the
        asker's from her checked token; a round computed again after an answer
        has no token at hand and goes with none, which only narrows the room.
        """
        target = StopTarget(
            channel=CHANNEL, assistant=state.assistant_account, action=STOP_ACTION, person=ask.asker
        )
        if state.core is None or await state.held(target):
            return
        room = channel_room(ask.room)
        members = (*sorted(ask.members), state.assistant_account)
        event = ChannelEvent(
            CHANNEL,
            room,
            ask.asker,
            ask.asker,
            "message",
            ask.message_id,
            text,
            mentions=frozenset({state.assistant_account}),
            direct=False,
        )
        dm = DirectRoom(room_of(ask.asker), (ask.asker, state.assistant_account))
        # The room's entries and the asker's own entries with a source, for exactly
        # the members this round is computed for (ASS-26, ASS-07-A2/A3).
        try:
            memory = tuple(text for _, text in await effective(ask.room, ask.asker, ask.members))
        except RoomError:
            return  # the asker left meanwhile: nothing goes to the core for her

        await state.core.deliver(
            encode_event(
                event,
                source=SOURCE,
                members=members,
                dm=dm,
                memory=memory,
                person=EventPerson.signed_in(ask.asker, roles),
            )
        )

    async def personal(asker: str, members: frozenset[str]) -> list[tuple[int, str]]:
        """The asker's own entries with a source that every member may see now (d&a 2.4).

        Never an entry without a source, never with "memory off", never an
        expired one; each source is checked per member with that member's
        rights (`check_access` through the gate), a failing check counts as no.
        """
        shared, refs = state.shared, state.delivery.refs
        if shared is None or refs is None:
            return []
        stored = await shared.settings(asker) or {}
        if stored.get("learning_mode") == LearningMode.OFF.value:
            return []
        now = state.clock().timestamp()
        mine = [
            (i, e) for i, e in await shared.memory(asker) if not state.memory.policy.due(e, now=now)
        ]

        async def sees(member: str, ref: SourceRef) -> bool:
            target = Ref(ref.catalog_id, ref.resource_type, ref.resource_id)
            return await refs.link(member, target) is not None

        found = await room_entries(mine, members, sees, limit=ROOM_MEMORY_MAX)
        return [(i, e.content) for i, e in found]

    async def effective(room_id: str, asker: str, members: frozenset[str]) -> list[tuple[str, str]]:
        """The entries a question of `asker` carries now, as (id, text) (ASS-07-A4).

        The room's entries first, then the asker's own; at most the number one
        event carries. RoomError when the asker is no member.
        """
        out: list[tuple[str, str]] = []
        if state.room_memory is not None:
            found = await state.room_memory.model_entries(room_id, asker, members)
            out += [(USED_ROOM + e.id, e.text) for e in found]
        else:
            await rooms().visible(room_id, asker)
        out += [(f"{USED_PERSONAL}{i}", text) for i, text in await personal(asker, members)]
        return out[:ROOM_MEMORY_MAX]

    async def api_effective(request: Request) -> Response:
        """The entries a question of the caller in the room would carry now (ASS-07-A4)."""
        request.scope["route_name"] = "api_room_memory_effective"
        me = request.state.caller.subject
        try:
            room = await rooms().visible(request.path_params["room_id"], me)
            found = await effective(room.id, me, room.member_ids)
        except RoomError as exc:
            return _refused(request, exc.code)
        entries = [{"id": eid, "text": text} for eid, text in found]
        return JSONResponse({"entries": entries}, headers=NO_STORE)

    async def answered(room_id: str, text: str, key: str, cid: str = "") -> Released:
        """Called by the channel route for `room:<id>`: keep, compute again or drop."""
        used: tuple[str, ...] = ()
        ask = await rooms().current(room_id, key)
        if ask is not None and key == ask.key("answer"):
            # The entries of the round's request, for the stamp of the answer (ASS-07-A4).
            try:
                used = tuple(i for i, _ in await effective(room_id, ask.asker, ask.members))
            except RoomError:
                used = ()
        out = await rooms().release(room_id, key, text, used=used)
        if out.kind == "again" and out.ask is not None:
            await deliver(out.ask, out.question)
        if out.kind == "notice" and out.ask is not None:
            # ASS-24-A6: in the security log for the asker only; no title, no
            # content, no member. The core's words for the note are not kept.
            state.audit.person_operation(
                sub=out.ask.asker,
                correlation_id=cid or uuid.uuid4().hex,
                client="assist-core",
                operation="room_withheld_notice",
                effect="write",
                object_ref={"type": "room", "id": room_id},
            )
        return out

    state.room_answer = answered
    if isinstance(state.room_memory, RoomMemory) and state.room_memory.refs is None:
        # Sources of an entry are checked like those of a reminder (`check_access`).
        state.room_memory.refs = state.delivery.refs
    ui_room_extras.register(app, state, form_of=form_of, refused=_refused, audit=audit)

    for path, handler, methods in (
        ("/rooms", list_page, ["GET"]),
        ("/rooms", create, ["POST"]),
        ("/rooms/{room_id}", room_page, ["GET"]),
        ("/rooms/{room_id}/lines", room_lines, ["GET"]),
        ("/rooms/{room_id}/messages", post, ["POST"]),
        ("/rooms/{room_id}/members", add_member, ["POST"]),
        ("/rooms/{room_id}/members/{person}/remove", remove_member, ["POST"]),
        ("/rooms/{room_id}/leave", leave, ["POST"]),
        ("/rooms/{room_id}/messages/{seq}/private-answer", private_answer, ["POST"]),
        ("/rooms/{room_id}/catch-up", catch_up, ["POST"]),
        ("/api/v1/me/rooms", api_rooms, ["GET"]),
        ("/api/v1/me/rooms/{room_id}", api_room, ["GET"]),
        ("/api/v1/me/rooms/{room_id}/lines", api_lines, ["GET"]),
        ("/api/v1/me/rooms/{room_id}/members", api_members, ["GET"]),
        ("/api/v1/me/rooms/{room_id}/memory/effective", api_effective, ["GET"]),
    ):
        app.add_api_route(path, handler, methods=methods, include_in_schema=False)
