"""Notices of papaia Studio for the chat window (F-ASS-15 Nr. 3, RE-74, ADR 0069).

Studio reads the person's preference itself and posts one signed notice to
`/hooks/studio` when the chat window is the channel. The call carries no
sign-in of a person; Studio's own key authenticates it, never the key of Flow.
Without that key the route is not registered. The route is internal like the
due service's (W-30): a call the proxy of the public host passed on finds no
route. What is taken becomes one line of the window of exactly the named
person, with the first line "From Studio", written by code: nothing of the
notice goes to assist-core, so no model reads it as an instruction. Each line
shown writes one `papaia.audit/1` row without the title.

Answers follow Flow's contract: 2xx ends the delivery, 4xx fails it without a
repeat, 5xx lets the sender try again.
"""

from __future__ import annotations

import json
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.api.state import Installation
from app.channels.web import CHANNEL, room_of
from app.core.flow_notice import NoticeError, verified, window_profile
from app.core.stops import StopTarget
from app.core.studio_notice import (
    ACTION,
    BODY_MAX,
    ORIGIN,
    PATH,
    SENDER,
    StudioNoticeError,
    may_show,
    parse,
)
from app.routers.api_due import PROXIED

_STATUS = {
    "ASSIST-NOTICE-SIGNATURE": 401,
    "ASSIST-NOTICE-WINDOW": 401,
    "ASSIST-NOTICE-ENVELOPE": 422,
    "ASSIST-NOTICE-PERSON": 422,
}


def register(app: FastAPI, state: Installation) -> None:
    secret = state.studio_notice_secret
    if not secret:
        return

    def answer(code: str, status: int) -> Response:
        return JSONResponse({"code": code}, status)

    async def stopped() -> bool:
        target = StopTarget(channel=CHANNEL, assistant=state.assistant_account, action=ACTION)
        return bool(await state.held(target))

    async def take(request: Request) -> Response:
        request.scope["route_name"] = "studio_notice"
        if any(h in request.headers for h in PROXIED):
            # Only Studio over the internal network: from outside there is no such route.
            return JSONResponse({"detail": "Not Found"}, 404)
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
                raise StudioNoticeError from None
            notice = parse(envelope, console=state.studio_console)
            if notice.delivery != delivery:
                # The id that names the delivery is the id that was signed.
                raise StudioNoticeError
            if not notice.person:
                # No id of the identity provider: the notice names nobody (ASS-03).
                raise StudioNoticeError("ASSIST-NOTICE-PERSON")
        except (NoticeError, StudioNoticeError) as exc:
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
            notice.person, notice.title, notice.link, notice.delivery, facts, origin=ORIGIN
        )
        if line is not None:
            state.chain.append(ACTION, actor=ORIGIN, subject=notice.person, facts=facts)
            state.audit.delivery(
                sub=notice.person,
                correlation_id=cid,
                service=SENDER,
                operation="studio_notice",
            )
        # A repeat of a shown delivery is a success for Studio and no second line.
        return answer("ASSIST-NOTICE-SHOWN", 200)

    app.add_api_route(PATH, take, methods=["POST"], include_in_schema=False)
