"""Page "Connections" (ADR 0020): the person's accounts in the platform's registry.

The page calls the registry with the person's own session, so it can only
ever show and change that person's accounts. A password goes straight to the
registry and is never shown or kept here. Without the registry
(`ASSIST_CONNECT_URL` unset) the page is not there: it answers 404, the
grant routes of the registry too, unless the identity provider asks the person
for an approval (CIBA, SE-03). The page then shows only that request, and the
navigation leads to it while one is waiting.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.api.approvals import NOTIFY_PATH, ApprovalError
from app.api.registry_grant_flow import CALLBACK, COOKIE, MAX_AGE, GrantFlowError
from app.api.state import Installation
from app.connectors.connect import ConnectError
from app.errors import message
from app.i18n.catalog import translate
from app.routers.chrome import chrome
from app.routers.ui_settings import ENV, _csrf_ok, _lang

# What a route of a page that is not there answers.
ABSENT = {"detail": "Not Found"}

# Codes of the registry and the text the person sees.
REFUSALS = {
    "CONNECT-TARGET-NOT-APPROVED": ("ASSIST-CONNECTIONS-TARGET", 409),
    "CONNECT-INVALID": ("ASSIST-CONNECTIONS-INVALID", 422),
    "CONNECT-NOT-FOUND": ("ASSIST-CONNECTIONS-NOT-FOUND", 404),
}


def register(app: FastAPI, state: Installation) -> None:
    async def render(request: Request, *, error: str = "", status: int = 200) -> Response:
        lang = _lang(request)
        reg, token = state.connections, request.state.token
        approvals = state.approvals
        pending = [] if approvals is None else approvals.pending_of(request.state.caller.subject)
        if reg is None and not pending:
            # No registry and nothing to approve: answered like a page that does not exist.
            return JSONResponse(ABSENT, 404)
        ctx: dict[str, Any] = {
            "available": reg is not None,
            "approvals": pending,
            "accounts": [],
            "targets": [],
            "services": [],
            "grant_available": False,
            "granted": False,
        }
        if reg is not None:
            ctx["grant_available"], ctx["granted"], gate_down = await _grant_status(
                state, request.state.caller.subject
            )
            if gate_down:
                error = error or message("ASSIST-SOURCE-UNAVAILABLE", lang)
            try:
                ctx["accounts"] = await reg.my_accounts(token)
                ctx["targets"] = await reg.approved_targets(token)
                ctx["services"] = await reg.installed(token)
            except ConnectError:
                error = error or message("ASSIST-SOURCE-UNAVAILABLE", lang)
                status = 503 if status == 200 else status  # noqa: PLR2004
        html = ENV.get_template("connections.html").render(
            **chrome(request, state, "connections"),
            **ctx,
            _=lambda text: translate(text, lang),
            lang=lang,
            csrf=request.cookies.get("assist_csrf", ""),
            error=error,
            # The dialog step of "Remove account": only the id of a listed account opens it.
            remove=request.query_params.get("remove", ""),
        )
        return HTMLResponse(html, status_code=status)

    async def refused(request: Request, exc: ConnectError) -> Response:
        code, status = REFUSALS.get(exc.code, ("ASSIST-SOURCE-UNAVAILABLE", 503))
        return await render(request, error=message(code, _lang(request)), status=status)

    async def page(request: Request) -> Response:
        return await render(request)

    async def add(request: Request) -> Response:
        form = dict(await request.form())
        if not _csrf_ok(request, form):
            return await render(
                request, error=message("ASSIST-API-FORBIDDEN", _lang(request)), status=403
            )
        if state.connections is None:
            return await render(request)
        body: dict[str, Any] = {
            "target": str(form.get("target", "")),
            "label": str(form.get("label", "")),
            "username": str(form.get("username", "")),
            "secret": {"password": str(form.get("password", ""))},
        }
        if str(form.get("path", "")).strip():
            body["path"] = str(form["path"]).strip()
        try:
            await state.connections.add_account(request.state.token, body)
        except ConnectError as exc:
            return await refused(request, exc)
        return RedirectResponse("/connections", 303)

    async def services(request: Request) -> Response:
        form = await request.form()
        if not _csrf_ok(request, dict(form)) or state.connections is None:
            return await render(
                request, error=message("ASSIST-API-FORBIDDEN", _lang(request)), status=403
            )
        chosen = [str(s) for s in form.getlist("service")]
        try:
            await state.connections.set_services(
                request.state.token, request.path_params["account"], chosen
            )
        except ConnectError as exc:
            return await refused(request, exc)
        return RedirectResponse("/connections", 303)

    async def delete(request: Request) -> Response:
        form = dict(await request.form())
        if not _csrf_ok(request, form) or state.connections is None:
            return await render(
                request, error=message("ASSIST-API-FORBIDDEN", _lang(request)), status=403
            )
        try:
            await state.connections.delete_account(
                request.state.token, request.path_params["account"]
            )
        except ConnectError as exc:
            return await refused(request, exc)
        return RedirectResponse("/connections", 303)

    register_grant(app, state, render)
    app.add_api_route("/connections", page, methods=["GET"], include_in_schema=False)
    app.add_api_route("/connections", add, methods=["POST"], include_in_schema=False)
    app.add_api_route(
        "/connections/{account}/services", services, methods=["POST"], include_in_schema=False
    )
    app.add_api_route(
        "/connections/{account}/delete", delete, methods=["POST"], include_in_schema=False
    )


async def _grant_status(state: Installation, person: str) -> tuple[bool, bool, bool]:
    """(gate configured, person granted, gate unreachable)."""
    if state.registry_grant is None:
        return False, False, False
    try:
        return True, await state.registry_grant.gate.granted(person), False
    except PermissionError:
        return True, False, True


def register_grant(
    app: FastAPI, state: Installation, render: Callable[..., Awaitable[Response]]
) -> None:
    """Granting Assist the person's own sign-in for the registry (ADR 0027)."""

    async def grant_start(request: Request) -> Response:
        if state.connections is None:
            return JSONResponse(ABSENT, 404)
        form = dict(await request.form())
        flow = state.registry_grant
        if not _csrf_ok(request, form) or flow is None:
            return await render(
                request, error=message("ASSIST-API-FORBIDDEN", _lang(request)), status=403
            )
        url, cookie = flow.start(request.state.caller.subject)
        r = RedirectResponse(url, 303)
        r.set_cookie(
            COOKIE,
            cookie,
            max_age=MAX_AGE,
            path="/connections/grant",
            httponly=True,
            samesite="lax",  # the identity provider sends the person back here
            secure=flow.secure,
        )
        return r

    async def grant_back(request: Request) -> Response:
        flow = state.registry_grant
        q = request.query_params
        if flow is None or state.connections is None:
            return JSONResponse(ABSENT, 404)
        try:
            await flow.finish(
                request.cookies.get(COOKIE),
                q.get("state", ""),
                q.get("code", ""),
                request.state.caller.subject,
            )
        except (GrantFlowError, ValueError):
            return await render(
                request, error=message("ASSIST-GRANT-FLOW", _lang(request)), status=400
            )
        except PermissionError:
            return await render(
                request, error=message("ASSIST-GRANT-FLOW", _lang(request)), status=403
            )
        r = RedirectResponse("/connections", 303)
        r.delete_cookie(COOKIE, path="/connections/grant")
        return r

    async def grant_revoke(request: Request) -> Response:
        if state.connections is None:
            return JSONResponse(ABSENT, 404)
        form = dict(await request.form())
        flow = state.registry_grant
        if not _csrf_ok(request, form) or flow is None:
            return await render(
                request, error=message("ASSIST-API-FORBIDDEN", _lang(request)), status=403
            )
        await flow.gate.revoke(request.state.caller.subject)
        return RedirectResponse("/connections", 303)

    register_approvals(app, state, render)
    app.add_api_route("/connections/grant", grant_start, methods=["POST"], include_in_schema=False)
    app.add_api_route(CALLBACK, grant_back, methods=["GET"], include_in_schema=False)
    app.add_api_route(
        "/connections/grant/revoke", grant_revoke, methods=["POST"], include_in_schema=False
    )


def register_approvals(
    app: FastAPI, state: Installation, render: Callable[..., Awaitable[Response]]
) -> None:
    """Approval requests of the identity provider (CIBA, ADR 0027)."""

    async def notify(request: Request) -> Response:
        # Only the identity provider may notify: its signed token is the sign-in.
        refused = JSONResponse({"code": "ASSIST-API-UNAUTHENTICATED"}, 401)
        approvals = state.approvals
        if approvals is None:
            return refused
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return refused
        try:
            await approvals.receive(request.headers.get("authorization", ""), body)
        except ApprovalError:
            return refused
        return Response(status_code=201)

    async def approval(request: Request, request_id: str) -> Response:
        form = dict(await request.form())
        approvals = state.approvals
        if not _csrf_ok(request, form) or approvals is None:
            return await render(
                request, error=message("ASSIST-API-FORBIDDEN", _lang(request)), status=403
            )
        try:
            await approvals.answer(
                request_id, request.state.caller.subject, allow=form.get("allow") == "1"
            )
        except ApprovalError:
            return await render(
                request, error=message("ASSIST-GRANT-APPROVAL", _lang(request)), status=404
            )
        if form.get("allow") == "1" and state.registry_grant is not None:
            # The gate fetches the approved session now; if this call is lost,
            # the next use of the registry fetches it.
            with contextlib.suppress(PermissionError):
                await state.registry_grant.gate.collect(request.state.caller.subject)
        # Without the registry the page holds only requests: back to the conversation
        # once none of this person is left.
        stay = state.connections is not None or approvals.pending_of(request.state.caller.subject)
        return RedirectResponse("/connections" if stay else "/chat", 303)

    app.add_api_route(NOTIFY_PATH, notify, methods=["POST"], include_in_schema=False)
    app.add_api_route(
        "/connections/approval/{request_id}", approval, methods=["POST"], include_in_schema=False
    )
