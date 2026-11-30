"""`POST /internal/due`: due events of `assist-timer` (F-ASS-14, W-15; ADR 0041).

The call carries no sign-in of a person; the secret shared with the due service
authenticates it. Without that secret the route is not registered. The event
names a job and nothing else. Owner and text come from the store, and the line
goes to the window of the reminder's owner.

Answers follow what the timer does with them: 2xx marks the job, anything else
leaves it for the next round.

The emergency stop holds delivery (F-ASS-29): a stop of the organisation or of
the owner, in this process or in assist-db, answers 503 and the job stays.
Stops that cannot be read count as a stop. After lifting, the timer sends the
job again and the line says it is late (ASS-34-A2). Each line shown and each
mail sent writes one audit row without its text; a delivery moved to the end
of the quiet hours writes one for the new job (F-ASS-15).

Only the network of the due service reaches the route: a call the proxy of the
public host passed on (it carries forwarding headers) finds no route, and with
`ASSIST_DUE_SOURCES` set the peer address must lie in one of those networks.
"""

from __future__ import annotations

from collections.abc import Callable
from ipaddress import ip_address

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.api.state import Installation
from app.channels.web import CHANNEL
from app.core import due_event
from app.core import occasions as occ
from app.core.platform_tools import ToolError
from app.core.reminders import Due, Job, deliver
from app.core.room_reminders import KINDS as ROOM_KINDS
from app.core.room_reminders import RoomDue, RoomReminders, deliver_room
from app.core.stops import StopTarget
from app.services.gate_occasions import GateSource

ACTION = "reminder.deliver"
# The service that hands the job in; it acts for the owner, never as her.
TIMER = "assist-timer"

_STATUS = {"ASSIST-DUE-SIGNATURE": 401, "ASSIST-DUE-WINDOW": 401, "ASSIST-DUE-EVENT": 422}
_CODES = {
    "delivered": "ASSIST-DUE-DELIVERED",
    "settled": "ASSIST-DUE-DONE",
    # Quiet hours: this job is done, a new one at their end delivers (ASS-16-A3).
    "deferred": "ASSIST-DUE-DEFERRED",
}
# The operation of each channel in the audit row.
_DELIVERED = {"chat": "reminder_deliver", "mail": "reminder_mail"}
_ROOM_DELIVERED = {"chat": "room_reminder_deliver", "mail": "room_reminder_mail"}
# Not marked: the timer sends it again when it is due, or after the stop.
_HELD = {"early": ("ASSIST-DUE-EARLY", 425), "stopped": ("ASSIST-DUE-STOPPED", 503)}
# Headers the proxy in front of the public host sets. The timer reaches
# assist-api directly over its own network and never sends them.
PROXIED = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip")


def _receipt(state: Installation, cid: str) -> Callable[[Due], None] | None:
    """The delivery as a line of the erasure journal (ASS-19-A3, RE-47); None without one."""
    erasure = state.erasure
    if erasure is None:
        return None

    def receipt(due: Due) -> None:
        erasure.delivered(due, correlation_id=cid)

    return receipt


def register(app: FastAPI, state: Installation) -> None:  # noqa: PLR0915 - one route, its checks and rows
    secret = state.due_secret
    if not secret:
        return

    def answer(code: str, status: int) -> Response:
        return JSONResponse({"code": code}, status)

    def from_timer_network(request: Request) -> bool:
        """Only the timer's network reaches the route (F-ASS-14, W-15)."""
        if any(h in request.headers for h in PROXIED):
            return False
        if not state.due_sources:
            return True
        peer = request.client.host if request.client else ""
        try:
            addr = ip_address(peer)
        except ValueError:
            return False
        return any(addr in net for net in state.due_sources)

    async def stopped(owner: str) -> bool:
        """A stop of the organisation or of the owner holds (ASS-34-A2, A4)."""
        target = StopTarget(
            channel=CHANNEL, assistant=state.assistant_account, action=ACTION, person=owner
        )
        return bool(await state.held(target))

    async def take(request: Request) -> Response:
        request.scope["route_name"] = "internal_due"
        if not from_timer_network(request):
            # As if the route did not exist, before anything of the body is read.
            return JSONResponse({"detail": "Not Found"}, 404)
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > due_event.BODY_MAX:
            return answer("ASSIST-DUE-EVENT", 413)
        body = await request.body()
        if len(body) > due_event.BODY_MAX:
            return answer("ASSIST-DUE-EVENT", 413)
        now = state.clock()
        try:
            wid = due_event.verify(secret, request.headers, body, now=now.timestamp())
            job = due_event.decode(body)
        except due_event.DueError as exc:
            return answer(exc.code, _STATUS[exc.code])
        if await state.reminders.seen(wid, now):
            return answer("ASSIST-DUE-REPLAY", 409)
        cid = request.state.correlation_id

        def audit(owner: str, channel: str) -> None:
            state.audit.delivery(
                sub=owner, correlation_id=cid, service=TIMER, operation=_DELIVERED[channel]
            )

        def deferred(owner: str) -> None:
            state.audit.service_operation(
                account=TIMER,
                correlation_id=cid,
                operation="reminder_defer",
                effect="write",
                person=owner,
                objects=["timer_jobs"],
                count=1,
            )

        def retired(owner: str) -> None:
            # The retention period of an ended reminder is over (ASS-18-A3).
            state.audit.service_operation(
                account=TIMER,
                correlation_id=cid,
                operation="reminder_retire",
                effect="delete",
                person=owner,
                objects=["reminders"],
                count=1,
            )

        if job.kind == occ.KIND:
            return await occasion(job, cid, audit)
        if job.kind in ROOM_KINDS:
            return await room(job, cid, deferred)

        outcome = await deliver(
            state.reminders,
            state.chat,
            job,
            now=now,
            stopped=stopped,
            delivery=state.delivery,
            delivered_to=audit,
            retired_for=retired,
            receipt=_receipt(state, cid),
            deferred_for=deferred,
        )
        if outcome in _HELD:
            return answer(*_HELD[outcome])
        return answer(_CODES[outcome], 200)

    async def room(job: Job, cid: str, deferred: Callable[[str], None]) -> Response:
        """A room reminder or a member's waiting notice (ADR 0058); membership at delivery."""
        rr = state.room_reminders
        if not isinstance(rr, RoomReminders):
            return answer("ASSIST-DUE-DONE", 200)

        def noticed(person: str, channel: str) -> None:
            state.audit.delivery(
                sub=person, correlation_id=cid, service=TIMER, operation=_ROOM_DELIVERED[channel]
            )

        def posted(due: RoomDue) -> None:
            state.audit.service_operation(
                account=TIMER,
                correlation_id=cid,
                operation="room_reminder_post",
                effect="write",
                person=due.reminder.created_by,
                objects=["room_messages"],
                count=1,
            )

        def missed(person: str) -> None:
            # No channel took the member's notice: on record, never silently lost.
            state.audit.service_operation(
                account=TIMER,
                correlation_id=cid,
                operation="room_reminder_undelivered",
                effect="send",
                person=person,
                objects=["room_reminders"],
                count=1,
            )

        outcome = await deliver_room(
            rr.rooms,
            rr.store,
            state.chat,
            job,
            now=state.clock(),
            stopped=stopped,
            delivery=state.delivery,
            lang=rr.lang,
            delivered_to=noticed,
            deferred_for=deferred,
            posted=posted,
            undelivered=missed,
        )
        if outcome in _HELD:
            return answer(*_HELD[outcome])
        return answer(_CODES[outcome], 200)

    async def occasion(job: Job, cid: str, audit: Callable[[str, str], None]) -> Response:
        """A check of a rule on an occasion (ADR 0047); the job stays while the archive is away."""
        if state.occasion_gate is None:
            return answer("ASSIST-OCCASION-UNAVAILABLE", 503)

        def held(owner: str) -> None:
            # The rule was held: its delegation is gone (ASS-15-A5).
            state.audit.service_operation(
                account=TIMER,
                correlation_id=cid,
                operation="reminder_hold",
                effect="write",
                person=owner,
                objects=["reminders"],
                count=1,
            )

        try:
            outcome = await occ.check(
                state.reminders,
                GateSource(state.occasion_gate),
                state.chat,
                job,
                now=state.clock(),
                stopped=stopped,
                check_s=state.occasion_check_s,
                # A found document is shown in the conversation only.
                delivered_to=lambda owner: audit(owner, "chat"),
                held_for=held,
            )
        except ToolError:
            return answer("ASSIST-TOOLS-UNREACHABLE", 503)
        if outcome in _HELD:
            return answer(*_HELD[outcome])
        return answer(_CODES[outcome], 200)

    app.add_api_route(due_event.PATH, take, methods=["POST"], include_in_schema=False)
