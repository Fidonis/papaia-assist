"""`POST /api/v1/channels/chat_window/test`: the test message of My area (F-ASS-15, MF-12).

My area calls the route with the person's token of the audience `assist-api`
(ME-07-A8); the middleware has checked it with the realm's chain like every
route of the module, so a token of another audience or of a service account
never gets here. The route takes no body: any field is refused with 422.

The card goes only into the caller's own conversation, as a delivery line of
the chat window ("Zugestellte Erinnerungen"); its text is fixed and names the
installation. Quiet hours and the preferred channel do not apply, and no mail
goes out. A halt of the platform or an emergency stop answers 503, as for
every write. At most 3 per person within 10 minutes, counted before the card
is posted; the fourth answers 429 `ASSIST-TEST-RATE-LIMITED` with
`Retry-After`. Each call writes one `papaia.audit/1` row without text.
"""

from __future__ import annotations

import json
import re
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.api.auth import Caller
from app.api.state import Installation
from app.channels.web import CHANNEL
from app.core.channel_test import (
    ACTION,
    BODY_MAX,
    KEY_PREFIX,
    LIMITED,
    PATH,
    SENT,
    STOPPED,
    card_text,
)
from app.core.stops import StopTarget
from app.errors import message

MEMBER = "assist-member"
INVALID = "ASSIST-API-INVALID"
FORBIDDEN = "ASSIST-API-FORBIDDEN"
NO_STORE = {"Cache-Control": "no-store"}
# The platform's correlation header, as My area sends it on the module API (ADR 0043).
PLATFORM_CORRELATION = "X-Papaia-Correlation-Id"
_CORRELATION = re.compile(r"[A-Za-z0-9-]{1,64}")


def correlation_of(request: Request) -> str:
    """My area's correlation id when it sent one, else the id of this request."""
    sent = request.headers.get(PLATFORM_CORRELATION, "")
    return sent if _CORRELATION.fullmatch(sent) else str(request.state.correlation_id)


def lang_of(request: Request) -> str:
    """English when the request asks for it first, German otherwise (MF-12)."""
    accept = request.headers.get("Accept-Language", "").strip().lower()
    return "en" if accept.startswith("en") else "de"


async def _empty(request: Request) -> bool:
    """No body, or an empty JSON object; anything else is a field the route does not take."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > BODY_MAX:
        return False
    raw = b""
    # Read at most one byte past the limit, also without a declared length.
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > BODY_MAX:
            return False
    if not raw.strip():
        return True
    try:
        body = json.loads(raw)
    except ValueError:
        return False
    return isinstance(body, dict) and not body


def register(app: FastAPI, state: Installation) -> None:
    def answer(code: str, status: int, lang: str, **headers: str) -> Response:
        body = {"code": code} if code == SENT else {"code": code, "message": message(code, lang)}
        return JSONResponse(body, status, headers={**NO_STORE, **headers})

    def row(request: Request, caller: Caller, refused: str | None = None) -> None:
        state.audit.channel_test(
            sub=caller.subject,
            correlation_id=correlation_of(request),
            client=caller.azp,
            refused=refused,
        )

    async def held(person: str) -> bool:
        target = StopTarget(
            channel=CHANNEL, assistant=state.assistant_account, action=ACTION, person=person
        )
        return bool(await state.held(target))

    async def test(request: Request) -> Response:
        request.scope["route_name"] = "channel_test"
        caller: Caller = request.state.caller
        lang = lang_of(request)
        # The person's own test only; the administration has no view here (DS-06).
        if MEMBER not in caller.roles:
            row(request, caller, FORBIDDEN)
            return answer(FORBIDDEN, 403, lang)
        if not await _empty(request):
            row(request, caller, INVALID)
            return answer(INVALID, 422, lang)
        person = caller.subject
        if await held(person):
            row(request, caller, STOPPED)
            return answer(STOPPED, 503, lang)
        wait = await state.channel_tests.take(person, state.clock())
        if wait is not None:
            row(request, caller, LIMITED)
            return answer(LIMITED, 429, lang, **{"Retry-After": str(wait)})
        text = card_text(state.installation_name, lang)
        await state.chat.add(person, "assistant", text, KEY_PREFIX + uuid.uuid4().hex)
        row(request, caller)
        return answer(SENT, 202, lang)

    app.add_api_route(PATH, test, methods=["POST"], include_in_schema=False)
