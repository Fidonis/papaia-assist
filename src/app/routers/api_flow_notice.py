"""Notifications of papaia Flow for the chat window (ADR 0034).

Flow posts one signed event per delivery to `/hooks/flow`. The call carries
no sign-in of a person; the shared secret of the installation authenticates
it. Without that secret the route is not registered. What is taken becomes a
line of the window of exactly the named person, written by code: nothing of
the event goes to assist-core, so no model reads it as an instruction. A
notice that the named run ended makes that person's rules on the run due
(ADR 0066); the due service then delivers them by her preference.

Answers follow what Flow does with them: 2xx ends the delivery, 4xx fails it
without a repeat, 5xx lets Flow try again.
"""

from __future__ import annotations

import json
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.api.state import Installation
from app.channels.web import CHANNEL, room_of
from app.core import run_occasions as runs
from app.core.flow_notice import (
    ACTION,
    BODY_MAX,
    ORIGIN,
    PATH,
    SENDER,
    NoticeError,
    may_show,
    parse,
    verified,
    window_profile,
)
from app.core.stops import StopTarget

_STATUS = {
    "ASSIST-NOTICE-SIGNATURE": 401,
    "ASSIST-NOTICE-WINDOW": 401,
    "ASSIST-NOTICE-ENVELOPE": 422,
    "ASSIST-NOTICE-PERSON": 422,
}


def register(app: FastAPI, state: Installation) -> None:
    secret = state.flow_notice_secret
    if not secret:
        return

    def answer(code: str, status: int) -> Response:
        return JSONResponse({"code": code}, status)

    async def stopped() -> bool:
        target = StopTarget(channel=CHANNEL, assistant=state.assistant_account, action=ACTION)
        return bool(await state.held(target))

    async def take(request: Request) -> Response:
        request.scope["route_name"] = "flow_notice"
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > BODY_MAX:
            return answer("ASSIST-NOTICE-ENVELOPE", 413)
        body = await request.body()
        if len(body) > BODY_MAX:
            return answer("ASSIST-NOTICE-ENVELOPE", 413)
        try:
            delivery = verified(secret, request.headers, body, now=time.time())
            try:
                envelope = json.loads(body)
            except ValueError:
                raise NoticeError("ASSIST-NOTICE-ENVELOPE") from None
            notice = parse(envelope, console=state.flow_console)
            if notice.delivery != delivery:
                # The id that names the delivery is the id that was signed.
                raise NoticeError("ASSIST-NOTICE-ENVELOPE")
            if not notice.person:
                # No id of the identity provider: the notice names nobody (ASS-03).
                raise NoticeError("ASSIST-NOTICE-PERSON")
        except NoticeError as exc:
            return answer(exc.code, _STATUS[exc.code])
        if await stopped():
            return answer("ASSIST-NOTICE-STOPPED", 503)
        room = room_of(notice.person)
        if not may_show(window_profile(room, notice.person), notice).allowed:
            return answer("ASSIST-NOTICE-AUDIENCE", 403)
        cid = request.state.correlation_id
        # A person who never opened the assistant is entered by her id alone;
        # the line waits in her window for her first sign-in (ASS-03-A1).
        if await state.persons.register(notice.person):
            state.audit.person_registered(sub=notice.person, correlation_id=cid, service=SENDER)
        facts = notice.facts()
        line = await state.chat.notice(
            notice.person, notice.title, notice.link, notice.delivery, facts
        )
        if line is not None:
            state.chain.append(ACTION, actor=ORIGIN, subject=notice.person, facts=facts)
            state.audit.delivery(
                sub=notice.person, correlation_id=cid, service=SENDER, operation="flow_notice"
            )
        # The end of a run her rules wait for makes them due once (ASS-15-A4); a
        # repeat or a later notice finds them due or delivered and adds nothing.
        due = await runs.notice_arrived(state.reminders, notice, now=state.clock())
        if due:
            state.audit.service_operation(
                account=SENDER,
                correlation_id=cid,
                operation="reminder_run_due",
                effect="write",
                person=notice.person,
                objects=["reminders", "timer_jobs"],
                count=len(due),
            )
        # A repeat of a shown delivery is a success for Flow and no second line.
        return answer("ASSIST-NOTICE-SHOWN", 200)

    app.add_api_route(PATH, take, methods=["POST"], include_in_schema=False)
