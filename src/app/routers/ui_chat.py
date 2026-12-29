"""Chat window of the web workplace (ADR 0020) and its channel endpoints.

`/chat` is the page of the signed-in person. `/channel/send` and
`/channel/typing` take the core's answers; they carry no sign-in of a person
and are checked by the signature of assist-core instead (AR-08).

The states of the window follow the kit's patterns (ASS-46, ADR 0045): the
first use shows example sentences (pattern 6), an awaited answer shows the
loading state with its second stage after 10 seconds (pattern 7), and every
failure is a message of pattern 8 in the conversation (`app.states`). After 30
seconds without an answer the window stops waiting and says so.

A reminder delivered in the window counts as opened once the window shows the
line of its latest delivery to its person; then no fallback delivery follows
(F-ASS-15, ASS-16-A2). The line of an earlier delivery opens nothing.

An open window learns of a new line at once (ASS-42-A2): `/chat/events` is a
stream of server-sent events on the page's own session that names the number
of each new line of the person, never its text, woken by the store when a
line of hers is kept; the window then redraws its lines. Before each event
the server asks again whether the sign-in still holds for the same person; a
stream ends after `LIVE_S` seconds or with the sign-in, and the window opens
the next one. Without the stream the window still asks at the interval it
names.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from papaia_kit.ui import messages as kit_messages
from papaia_kit.ui.address import target_url

from app import states
from app.api.delegation_flow import PATH, RECEIPT, receipt_text
from app.api.state import Installation
from app.channels.codec import (
    DirectRoom,
    EventPerson,
    decode_send,
    decode_typing_off,
    encode_event,
    send_action,
    send_card,
    send_code,
    send_params,
)
from app.channels.contract import ChannelEvent, ContractError
from app.channels.web import CHANNEL, MAX_TEXT, SOURCE, ChatLine, person_of, room_of
from app.core import triggers
from app.core.group_rooms import RoomError, room_of_channel
from app.core.memory_capture import CARD_CODES, LABEL_TEXT, UNDO_S, UNUSED
from app.core.reminder_intents import ReminderAction
from app.core.room_intents import RoomAction
from app.core.stops import StopTarget
from app.core.write_card import CARD_LABEL, CARD_WRITE, SEP
from app.i18n.catalog import translate
from app.routers import ui_cards
from app.routers.chrome import chrome
from app.routers.ui_settings import ENV, _csrf_ok, _lang
from app.services.inlet import Inlet, InletError
from app.tracing import HEADER, correlation_id

CORE_SOURCE = "assist-core"
CHANNEL_PATHS = frozenset({"/channel/send", "/channel/typing"})
# The stop that halts the assistant's answers in this window (ADR 0034).
STOP_ACTION = "chat.reply"
# Pattern 7: second stage of the loading state, and the end of waiting (M-03).
SLOW_AFTER = 10
GIVE_UP_AFTER = 30
# Key of a reminder's delivery line: reminder:<id>:<due time>:<attempt>.
REMINDER_KEY = "reminder:"
_DELIVERY_KEY = re.compile(
    r"reminder:([0-9a-f]{32}):(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z):([1-9]\d{0,2})"
)
# First use (F-ASS-05, ASS-46-A1): at most five example sentences, among them one
# to remember, one to be reminded and one question to the archive; a click fills
# the field and sends nothing.
EXAMPLES = (
    "What is on my calendar today?",
    "Remember that I prefer meetings in the morning.",
    "Remind me tomorrow at 9 to call the office.",
    "Which documents in the archive mention the framework contract?",
    "What can you do for me?",
)


# The note on unread deliveries at the top of the window (ASS-42-A1).
UNREAD_ONE = "1 unread delivery"
UNREAD_MANY = "{n} unread deliveries"

# Header of the page script's requests: answer with the lines, not a redirect.
FRAGMENT = "X-Assist-Fragment"

# The window's event stream (ASS-42-A2): how long one stream stays open and
# after how long the browser opens the next. It waits for the person's new
# lines (`WebChat.new_lines`) and never polls.
LIVE_PATH = "/chat/events"
LIVE_S = 25.0
RETRY_MS = 2000
# The number of a line: what the window last has, in the query or the browser's header.
_AFTER = re.compile(r"0|[1-9][0-9]{0,17}")


def _after(request: Request) -> int | None:
    """The last line the window has; None for anything else or another parameter."""
    if set(request.query_params) - {"after"}:
        return None
    given = request.headers.get("last-event-id") or request.query_params.get("after", "0")
    return int(given) if _AFTER.fullmatch(given) else None


def _event(kind: str, data: str, *, seq: int | None = None) -> str:
    head = f"id: {seq}\n" if seq is not None else ""
    return f"{head}event: {kind}\ndata: {data}\n\n"


def _mark(lines: list[ChatLine], *, waiting: bool, slow: bool = False) -> str:
    """What the window shows: its newest line and the stage of the awaited answer."""
    return f"{lines[-1].seq if lines else 0}-{int(waiting) + int(slow)}"


def _waited(lines: list[ChatLine], *, now: int) -> int:
    """Seconds since the person's last message, for the stages of pattern 7."""
    last = next((line.at for line in reversed(lines) if line.sender == "person"), now)
    return max(0, now - last)


def _reminders_shown(lines: list[ChatLine]) -> dict[str, datetime]:
    """Each reminder the window shows, with the due time of its newest line.

    The store opens a reminder only when that is the due time of its latest
    delivery, so a line of an earlier delivery opens nothing.
    """
    found: dict[str, datetime] = {}
    for line in lines:
        if line.sender != "assistant" or not line.key.startswith(REMINDER_KEY):
            continue
        key = _DELIVERY_KEY.fullmatch(line.key)
        if key is None:
            continue
        try:
            due_at = datetime.strptime(key[2], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        except ValueError:
            continue
        found[key[1]] = due_at
    return found


# Where a message of the window opens My area from (the kit's `from`): the module,
# as the frame's rows into My area do; the window has no conversation id.
FROM_CHAT = "assistant:home:-"


def links_of(state: Installation) -> states.Links:
    """The targets of a message's next step in this installation; None where there is none."""
    catalog = state.platform.get() if state.platform is not None else None

    def href(target: str) -> str | None:
        if target == "grant":
            return PATH if state.delegation is not None else None
        kind, _, name = target.partition(":")
        if kind != "me" or catalog is None:
            return None
        return target_url(catalog, "me", name, from_value=FROM_CHAT)

    return href


def _shown(line: ChatLine, lang: str, links: states.Links | None = None) -> Any:
    """A line as the window shows it; an error line carries its message of pattern 8."""
    if line.sender == "card":
        return _card(line, lang)
    if line.sender != "error":
        return line
    parsed = states.parse_line(line.text)
    if parsed is None:
        cid = line.text.partition(" ")[2].partition(" ")[0] or "-"
        return _ErrorLine(line, states.message("PK-INTERNAL-001", lang, cid))
    code, cid, values = parsed
    return _ErrorLine(line, states.message(code, lang, cid, params=values, links=links))


_CARD_KINDS = {
    "ASSIST-MEMORY-CARD-PROPOSED": "proposed",
    "ASSIST-MEMORY-CARD-SUGGESTED": "suggested",
    "ASSIST-MEMORY-CARD-SAVED": "saved",
    "ASSIST-MEMORY-CARD-DELETE": "delete",
    CARD_WRITE: "write",
}


class _CardLine:
    """A card of remembering (ADR 0049): kind, label sentence and content, never markup."""

    sender = "card"

    def __init__(
        self, line: ChatLine, kind: str, label: str, content: str, *, unused: bool = False
    ) -> None:
        self.seq, self.at, self.kind = line.seq, line.at, kind
        self.label, self.content = label, content
        # The label is a sentence then: the entry is not used, and why.
        self.unused = unused


class _WriteCardLine:
    """The card of a writing tool (ADR 0055): heading and parts as text, never markup."""

    sender = "card"
    kind = "write"

    def __init__(self, line: ChatLine, parts: list[str]) -> None:
        self.seq, self.at, self.heading, self.parts = line.seq, line.at, parts[0], parts[1:]


def _card(line: ChatLine, lang: str) -> Any:
    code, _, rest = line.text.partition(" ")
    label, _, content = rest.partition(" ")
    if code in ui_cards.CARD_CODES and label == ui_cards.CARD_LABEL:
        # A card of the model's wish about a reminder (ADR 0062), drawn in her language.
        card = ui_cards.read_card(line.seq, line.at, code, content, lang)
        return card if card is not None else ChatLine(line.seq, "assistant", line.text, line.at)
    if code == CARD_WRITE and label == CARD_LABEL and content:
        return _WriteCardLine(line, content.split(SEP))
    if code not in CARD_CODES or label not in LABEL_TEXT or not content:
        return ChatLine(line.seq, "assistant", content or line.text, line.at)
    text = translate(LABEL_TEXT[label], lang)
    return _CardLine(line, _CARD_KINDS[code], text, content, unused=label in UNUSED)


def _buttons(lines: list[ChatLine], *, now: int) -> str:
    """Which buttons the newest card keeps: all, those without undo, or none.

    Only the newest line of the conversation answers a card: the core drops a
    card on any other message. "Rückgängig" goes after its window.
    """
    if not lines or lines[-1].sender != "card":
        return "none"
    code = lines[-1].text.partition(" ")[0]
    if code == "ASSIST-MEMORY-CARD-SAVED" and now - lines[-1].at > UNDO_S:
        return "no-undo"
    return "all"


def _card_closed(lines: list[ChatLine]) -> int:
    """The newest line that ends a form card: a message of the person or a saved card."""
    ends = (ln.seq for ln in lines if ln.sender == "person" or ln.key.startswith(ui_cards.SAVED))
    return max(ends, default=0)


def _unread_count(n: int, tr: Callable[[str], str]) -> str:
    """The note at the top of the window: how many deliveries she has not seen yet."""
    if n <= 0:
        return ""
    return tr(UNREAD_ONE) if n == 1 else tr(UNREAD_MANY).replace("{n}", str(n))


class _ErrorLine:
    """An error line with the message built in the person's language."""

    sender = "error"

    def __init__(self, line: ChatLine, message: states.Message) -> None:
        self.seq, self.at, self.message = line.seq, line.at, message


_FROM_ROOM = re.compile(r"assistant:room:([0-9a-f]{32})")
_SEQ = re.compile(r"[1-9][0-9]{0,17}")


async def _back(request: Request, state: Installation) -> dict[str, str] | None:
    """The way back to a room the person came from (F-ASS-20): only to her own room."""
    found = _FROM_ROOM.fullmatch(request.query_params.get("from", ""))
    seq = request.query_params.get("m", "")
    if found is None or state.rooms is None:
        return None
    try:
        room = await state.rooms.visible(found.group(1), request.state.caller.subject)
    except RoomError:
        return None
    anchor = f"#m-{seq}" if _SEQ.fullmatch(seq) else ""
    return {"href": f"/rooms/{room.id}{anchor}", "room": room.name}


async def _stopped(state: Installation, person: str) -> bool:
    """An emergency stop over the window's answers; stops that cannot be read count."""
    target = StopTarget(
        channel=CHANNEL, assistant=state.assistant_account, action=STOP_ACTION, person=person
    )
    return bool(await state.held(target))


def register(app: FastAPI, state: Installation) -> None:  # noqa: PLR0915
    async def name_of(person: str) -> str:
        settings = await state.load_settings(person)
        return str(settings.get("assistant_name", ""))

    async def error_line(
        person: str, code: str, cid: str, params: dict[str, str] | None = None
    ) -> None:
        body = states.line_body(code, cid, params)
        await state.chat.add(person, "error", body, uuid.uuid4().hex)

    async def view(request: Request, card: ui_cards.CardView | None = None) -> dict[str, Any]:
        """Lines, waiting state and stage of the window, shared by page and redraw."""
        person = request.state.caller.subject
        lang = _lang(request)
        found, waiting = await state.chat.lines(person), await state.chat.waiting(person)
        elapsed = _waited(found, now=int(time.time())) if waiting else 0
        if waiting and elapsed >= GIVE_UP_AFTER:
            # No answer in time: the window stops waiting and says what happened.
            await state.chat.set_waiting(person, on=False)
            await error_line(person, states.TIMED_OUT, request.state.correlation_id)
            found, waiting = await state.chat.lines(person), False
        shown = _reminders_shown(found)
        if shown:
            await state.reminders.opened(person, shown, state.clock())
        # Deliveries not shown before stand as unread in this drawing; from now
        # on they are read (ASS-42-A1).
        unseen = await state.chat.unread(person)
        if found:
            await state.chat.mark_read(person, found[-1].seq)
        tr: Callable[[str], str] = lambda t: translate(t, lang)  # noqa: E731
        buttons = _buttons(found, now=int(time.time()))
        return {
            "_": tr,
            # The kit's macros read the language (also in a redraw without the frame).
            "pk_lang": lang,
            # The newest line the window has, for its event stream (ASS-42-A2).
            "last": found[-1].seq if found else 0,
            "live": LIVE_PATH,
            "lines": [_shown(line, lang, links_of(state)) for line in found],
            # The buttons of a card post the fixed answer as the person's message.
            "buttons": buttons,
            "csrf": request.cookies.get("assist_csrf", ""),
            "name": await name_of(person),
            "waiting": waiting,
            "slow": kit_messages.text("patterns", lang, "loading_slow")
            if waiting and elapsed >= SLOW_AFTER
            else "",
            "mark": _mark(found, waiting=waiting, slow=waiting and elapsed >= SLOW_AFTER)
            # A card's buttons change with time, so they are part of what is shown.
            + ("" if buttons == "none" else f"-{buttons}"),
            "examples": [tr(x) for x in EXAMPLES],
            # A card of remembering or a reminder under the lines (ASS-47): never stored.
            "card": card,
            "card_closed": _card_closed(found),
            "unread": frozenset(unseen),
            "unread_first": min(unseen, default=0),
            "unread_count": _unread_count(len(unseen), tr),
        }

    async def lines(
        request: Request, *, have: str = "", card: ui_cards.CardView | None = None
    ) -> Response:
        values = await view(request, card)
        if have and have == values["mark"]:
            # Nothing new: the window keeps what it shows and where it is scrolled.
            return Response(status_code=204)
        return HTMLResponse(ENV.get_template("chat_lines.html").render(**values))

    async def show(
        request: Request, card: ui_cards.CardView | None = None, status: int = 200
    ) -> Response:
        values = await view(request, card) | chrome(request, state, "chat")
        html = ENV.get_template("chat.html").render(
            **values,
            session_expired=states.message(
                states.SESSION_EXPIRED, _lang(request), request.state.correlation_id
            ),
            # The receipt of a delegation granted on the way here (F-ASS-07).
            receipt=receipt_text(request.query_params.get(RECEIPT), _lang(request)),
            back=await _back(request, state),
        )
        return HTMLResponse(html, status)

    async def page(request: Request) -> Response:
        request.scope["route_name"] = "page_chat"
        # "Merken" and "Erinnerung" at the field open their card (F-ASS-09, F-ASS-12).
        kind = request.query_params.get("card", "")
        if kind == "reminder" and "text" in request.query_params:
            # "Ändern" on a card of the model's wish: its values, checked, nothing stored.
            return await show(request, ui_cards.prefilled(dict(request.query_params)))
        return await show(request, ui_cards.empty(kind) if kind in ui_cards.KINDS else None)

    async def show_lines(request: Request) -> Response:
        request.scope["route_name"] = "page_chat_lines"
        return await lines(request, have=request.query_params.get("have", ""))

    async def post(request: Request) -> Response:
        request.scope["route_name"] = "page_chat_post"
        form: dict[str, Any] = dict(await request.form())
        # The page script asks for the redrawn lines; a form without it reloads the page.
        fragment = request.headers.get(FRAGMENT) == "lines"
        if not _csrf_ok(request, form):
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        text = str(form.get("text", "")).strip()
        if not text or len(text) > MAX_TEXT:
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        person = request.state.caller.subject
        key = uuid.uuid4().hex
        await state.chat.add(person, "person", text, key)

        async def done() -> Response:
            return await lines(request) if fragment else RedirectResponse("/chat", 303)

        if await _stopped(state, person):
            # Halted by an emergency stop: nothing goes to the core (F-ASS-06 case 10).
            await error_line(person, states.STOPPED, request.state.correlation_id)
            return await done()
        wish = triggers.recognise(text)
        if wish is not None and wish.kind == "erinnern" and await ui_cards.at_limit(state, person):
            # At the limit of open reminders: the message, no card (F-ASS-06 case 7).
            await error_line(
                person, states.REMINDER_LIMIT, request.state.correlation_id, ui_cards.limit(state)
            )
            return await done()
        if wish is not None and wish.kind == "erinnern":
            # Read by code, never by the model: the card, nothing stored (ASS-47-A2).
            card = ui_cards.from_sentence(
                wish, now=state.clock(), zone=ZoneInfo(state.zone), lang=_lang(request)
            )
            return await lines(request, card=card) if fragment else await show(request, card)
        room = room_of(person)
        members = (person, state.assistant_account)
        event = encode_event(
            ChannelEvent(CHANNEL, room, person, person, "message", key, text, direct=True),
            source=SOURCE,
            members=members,
            dm=DirectRoom(room, members),
            # The person and her roles from the checked token, for the core's turn (ASS-01).
            person=EventPerson.signed_in(person, request.state.caller.roles),
        )
        if state.core is None or not await state.core.deliver(event):
            await error_line(person, states.CORE_DOWN, request.state.correlation_id)
            return await done()
        await state.chat.set_waiting(person, on=True)
        return await done()

    app.add_api_route("/chat", page, methods=["GET"], include_in_schema=False)
    app.add_api_route("/chat", post, methods=["POST"], include_in_schema=False)

    async def clear(request: Request) -> Response:
        """The person deletes her conversation (ASS-04-A4); only her own, never another's."""
        request.scope["route_name"] = "page_chat_clear"
        form: dict[str, Any] = dict(await request.form())
        if not _csrf_ok(request, form):
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        if set(form) != {"csrf"}:
            # The person is the one signed in; the form names nothing else.
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        caller = request.state.caller
        await state.chat.clear(caller.subject)
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=request.state.correlation_id,
            client=caller.azp,
            operation="conversation_delete",
            effect="delete",
        )
        if state.shared is not None:
            # After the lines: until both are gone, a new entry keeps the stricter label.
            await state.shared.clear_sources(caller.subject, room_of(caller.subject))
        return RedirectResponse("/chat", 303)

    async def live(request: Request) -> Response:
        """New lines of the signed-in person as they come (ASS-42-A2): numbers, no text."""
        request.scope["route_name"] = "page_chat_events"
        after = _after(request)
        if after is None:
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        person = request.state.caller.subject
        still: Callable[[], Any] = request.state.still_signed_in

        async def stream() -> Any:
            yield f"retry: {RETRY_MS}\n\n"
            last, end = after, time.monotonic() + LIVE_S
            hub = state.chat.new_lines
            woken = hub.listen(person)
            try:
                while not await request.is_disconnected():
                    # Cleared before reading: a line kept meanwhile wakes the next wait.
                    woken.clear()
                    for line in await state.chat.lines(person, after=last):
                        # Checked per event: only while she is still signed in as herself.
                        if not await still():
                            yield _event("end", "session")
                            return
                        yield _event("line", str(line.seq), seq=line.seq)
                        last = line.seq
                    try:
                        await asyncio.wait_for(woken.wait(), end - time.monotonic())
                    except TimeoutError:
                        break
            finally:
                hub.unlisten(person, woken)
            yield _event("end", "renew")

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            # Nothing on the way keeps or holds back the stream.
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    app.add_api_route("/chat/lines", show_lines, methods=["GET"], include_in_schema=False)
    app.add_api_route(LIVE_PATH, live, methods=["GET"], include_in_schema=False)
    app.add_api_route("/chat/clear", clear, methods=["POST"], include_in_schema=False)
    ui_cards.register(app, state, show)
    _register_channel(app, state)


def _register_channel(app: FastAPI, state: Installation) -> None:  # noqa: PLR0915
    """The provider side: answers of assist-core for the window (AR-08)."""
    inlet = Inlet({CORE_SOURCE: state.channel_secret}) if state.channel_secret else None

    def _checked(body: bytes, headers: dict[str, str]) -> dict[str, Any] | Response | None:
        if inlet is None:
            return JSONResponse({"code": "ASSIST-CHANNEL-OFF"}, 401)
        try:
            return inlet.receive(body, headers)
        except InletError as exc:
            return JSONResponse({"code": exc.code}, 401)

    async def channel_send(request: Request) -> Response:
        request.scope["route_name"] = "channel_send"
        ce = _checked(await request.body(), dict(request.headers))
        if isinstance(ce, Response):
            return ce
        if ce is None:  # a repeat: delivered already (NF-09)
            return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)
        try:
            room, text, key = decode_send(ce)
            room_id = room_of_channel(room)
            person = "" if room_id else person_of(room)
            # A wish for a group room (ADR 0058) goes only to a group room, a
            # wish about the person's reminders (ADR 0062) only to her window.
            action = send_action(ce)
            mine = isinstance(action, ReminderAction)
            if action is not None and (not room_id) != mine:
                raise ContractError("an action goes to a room of its kind only")
        except ContractError as exc:
            return JSONResponse({"code": getattr(exc, "code", "ASSIST-CHANNEL-ROOM")}, 422)
        if isinstance(action, ReminderAction):
            # Read and resolved here for the person of the window, never for another.
            cid = correlation_id(request.headers.get(HEADER))
            await ui_cards.from_core(state, person, key, action, cid)
            await state.chat.set_waiting(person, on=False)
            return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)
        if room_id and isinstance(action, RoomAction):
            # Carried out as the person who asked, while her question's round holds.
            if state.room_act is not None:
                cid = correlation_id(request.headers.get(HEADER))
                await state.room_act(room_id, key, action, cid)
            return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)
        if room_id:
            # A group room (ADR 0054): kept under the room lock or computed again.
            # An error of the model leaves no line in the shared room.
            if state.room_answer is not None and not states.FROM_MODEL.get(send_code(ce)):
                cid = correlation_id(request.headers.get(HEADER))
                await state.room_answer(room_id, text, key, cid)
            return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)
        shown = states.FROM_CORE.get(send_code(ce), "")
        card = send_card(ce)
        if card is not None:
            # A card of remembering: code, label and content; the window draws it.
            await state.chat.add(person, "card", " ".join(card), key)
        elif shown:
            # The window shows the error's message of pattern 8, not the text; the
            # values of its placeholders must be exactly the ones the code takes.
            cid = correlation_id(request.headers.get(HEADER))
            params = send_params(ce)
            try:
                if params is None:
                    raise states.StatesError("malformed values")
                body = states.line_body(shown, cid, params)
            except states.StatesError:
                return JSONResponse({"code": "ASSIST-CHANNEL-PARAMS"}, 422)
            await state.chat.add(person, "error", body, key)
        else:
            await state.chat.add(person, "assistant", text, key)
        await state.chat.set_waiting(person, on=False)
        return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)

    async def channel_typing(request: Request) -> Response:
        request.scope["route_name"] = "channel_typing"
        ce = _checked(await request.body(), dict(request.headers))
        if isinstance(ce, Response):
            return ce
        if ce is None:
            return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)
        try:
            room = decode_typing_off(ce)
            if room_of_channel(room):
                # A group room shows no waiting state of one person.
                return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)
            person = person_of(room)
        except ContractError as exc:
            return JSONResponse({"code": getattr(exc, "code", "ASSIST-CHANNEL-ROOM")}, 422)
        await state.chat.set_waiting(person, on=False)
        return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)

    app.add_api_route("/channel/send", channel_send, methods=["POST"], include_in_schema=False)
    app.add_api_route("/channel/typing", channel_typing, methods=["POST"], include_in_schema=False)
