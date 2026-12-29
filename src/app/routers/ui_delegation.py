"""Pages of the grant target `assistant:delegation` (F-ASS-07, oberflaeche 2.5; ADR 0039).

Every request is the signed-in person's own: the session decides who grants,
the flow cookie must belong to the same person, and every field of the form
and of the callback is checked here; unknown fields are refused.

A grant that holds the purpose `assist.event` releases the person's reminders
on an occasion that stand on "angehalten" (after a restore with new key
material, or after a revocation): they watch again from one check interval
on, with one audit row (ASS-19-A4). Only her own reminders are touched.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.api.delegation_flow import (
    CALLBACK,
    COOKIE,
    MAX_AGE,
    PATH,
    PRESET,
    PURPOSES,
    DelegationFlow,
    DelegationFlowError,
)
from app.api.state import Installation
from app.auth.platform_catalog import MAX_FROM_LENGTH
from app.errors import message
from app.i18n.catalog import translate
from app.routers.chrome import chrome
from app.routers.ui_settings import ENV, _csrf_ok, _lang

_FORM = {"csrf", "return_to", "purpose", "action"}
# What the identity provider sends back to the redirect address (RFC 6749 4.1.2, RFC 9207).
_CALLBACK = {"state", "code", "error", "error_description", "error_uri", "session_state", "iss"}
_UNAVAILABLE = {"", "ASSIST-GATE-UNREACHABLE", "ASSIST-GRANT-IDP"}
EVENT = PURPOSES["event"]
# An error code of the provider as it goes into the log; anything else stays out.
_ERROR = re.compile(r"[a-z_]{1,64}")

log = logging.getLogger(__name__)


def register(app: FastAPI, state: Installation) -> None:  # noqa: C901, PLR0915
    def render(
        request: Request,
        flow: DelegationFlow,
        *,
        return_to: str,
        chosen: tuple[str, ...] = PRESET,
        error: str = "",
        status: int = 200,
    ) -> HTMLResponse:
        lang = _lang(request)
        own = flow.own(return_to)
        html = ENV.get_template("delegation.html").render(
            **chrome(request, state, "delegation"),
            _=lambda text: translate(text, lang),
            lang=lang,
            csrf=request.cookies.get("assist_csrf", ""),
            purposes=tuple(PURPOSES),
            chosen=chosen,
            return_to=own,
            flow_link=flow.flow_link(own) if own else None,
            error=error,
        )
        return HTMLResponse(html, status_code=status)

    def refused(request: Request, code: str, status: int) -> Response:
        return HTMLResponse(message(code, _lang(request)), status_code=status)

    async def page(request: Request) -> Response:
        flow = state.delegation
        if flow is None:
            return refused(request, "ASSIST-DELEGATION-UNAVAILABLE", 404)
        if set(request.query_params) - {"return_to"}:
            return refused(request, "ASSIST-API-INVALID", 400)
        return render(request, flow, return_to=request.query_params.get("return_to", ""))

    async def submit(request: Request) -> Response:
        flow = state.delegation
        if flow is None:
            return refused(request, "ASSIST-DELEGATION-UNAVAILABLE", 404)
        form = await request.form()
        fields = dict(form)
        if not _csrf_ok(request, fields):
            return refused(request, "ASSIST-API-FORBIDDEN", 403)
        chosen = tuple(str(v) for v in form.getlist("purpose"))
        return_to = str(fields.get("return_to", ""))
        action = fields.get("action")
        if (
            set(fields) - _FORM
            or any(len(form.getlist(k)) > 1 for k in _FORM - {"purpose"})
            or action not in ("grant", "cancel")
            or len(return_to) > MAX_FROM_LENGTH
            or len(set(chosen)) != len(chosen)
            or not set(chosen) <= set(PURPOSES)
            or (action == "grant" and not chosen)
        ):
            return refused(request, "ASSIST-API-INVALID", 422)
        own = flow.own(return_to)
        if action == "cancel":
            return RedirectResponse(flow.back(own), 303)
        if flow.lifetime() is None:
            # Without the catalog no receipt date can be named: nothing starts.
            error = message("ASSIST-DELEGATION-UNAVAILABLE", _lang(request))
            return render(request, flow, return_to=own, chosen=chosen, error=error, status=503)
        url, cookie = flow.start(request.state.caller.subject, chosen, own)
        r = RedirectResponse(url, 303)
        r.set_cookie(
            COOKIE,
            cookie,
            max_age=MAX_AGE,
            path=PATH,
            httponly=True,
            samesite="lax",  # the identity provider sends the person back here
            secure=flow.secure,
        )
        return r

    async def callback(request: Request) -> Response:
        flow = state.delegation
        if flow is None:
            return refused(request, "ASSIST-DELEGATION-UNAVAILABLE", 404)
        q = request.query_params
        if set(q) - _CALLBACK or any(len(q.getlist(k)) > 1 for k in q):
            return refused(request, "ASSIST-API-INVALID", 400)
        try:
            pending = flow.pending(request.cookies.get(COOKIE), q.get("state", ""))
        except (DelegationFlowError, ValueError, KeyError, TypeError):
            return refused(request, "ASSIST-DELEGATION-FLOW", 400)
        if pending.person != request.state.caller.subject:
            return refused(request, "ASSIST-DELEGATION-FLOW", 403)
        if q.get("error") == "access_denied":
            # Cancelled at the identity provider: the same return, without a receipt.
            return _done(RedirectResponse(flow.back(pending.return_to), 303))
        life = flow.lifetime()
        lang = _lang(request)
        keep: dict[str, Any] = {"return_to": pending.return_to, "chosen": pending.chosen}
        if q.get("error"):
            # The provider refused the sign-in: the page says that nothing was granted.
            code = q["error"] if _ERROR.fullmatch(q["error"]) else "unknown"
            log.warning("sign-in for a delegation refused: %s", code)
            error = message("ASSIST-DELEGATION-FLOW", lang)
            return _done(render(request, flow, **keep, error=error, status=403))
        if not q.get("code"):
            return refused(request, "ASSIST-DELEGATION-FLOW", 400)
        if life is None:
            error = message("ASSIST-DELEGATION-UNAVAILABLE", lang)
            return _done(render(request, flow, **keep, error=error, status=503))
        try:
            kept = await flow.finish(pending, q["code"], life.max_days)
        except PermissionError as exc:
            unavailable = getattr(exc, "code", "") in _UNAVAILABLE
            code = "ASSIST-DELEGATION-UNAVAILABLE" if unavailable else "ASSIST-DELEGATION-FLOW"
            error = message(code, lang)
            return _done(
                render(request, flow, **keep, error=error, status=503 if unavailable else 403)
            )
        flow.record(
            "delegation_granted", pending.person, str(kept["id"]), request.state.correlation_id
        )
        await release(request, pending.person, kept.get("purposes"))
        return _done(RedirectResponse(flow.back(pending.return_to, flow.until(kept)), 303))

    async def release(request: Request, person: str, purposes: object) -> None:
        """Her held reminders on an occasion watch again after a grant for occasions."""
        if not isinstance(purposes, list) or EVENT not in purposes:
            return
        now = state.clock()
        count = await state.reminders.release_occasions(
            person, now=now, check_at=now + timedelta(seconds=state.occasion_check_s)
        )
        if count:
            state.audit.person_operation(
                sub=person,
                correlation_id=request.state.correlation_id,
                client=request.state.caller.azp,
                operation="reminder_release",
                effect="write",
                objects=["reminders"],
                count=count,
            )

    app.add_api_route(PATH, page, methods=["GET"], include_in_schema=False)
    app.add_api_route(PATH, submit, methods=["POST"], include_in_schema=False)
    app.add_api_route(CALLBACK, callback, methods=["GET"], include_in_schema=False)


def _done(response: Response) -> Response:
    response.delete_cookie(COOKIE, path=PATH)
    return response
