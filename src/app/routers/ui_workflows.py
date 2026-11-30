"""Page "Workflows" (ADR 0029): the organisation releases workflows of Flow.

Only the administration sees the page. The list is what Flow offers the
signed-in administrator; a release holds for every person, and Flow still
decides per person who may start what.
"""

from __future__ import annotations

import contextlib

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.api.state import Installation
from app.core.workflow_start import WorkflowError
from app.errors import message
from app.i18n.catalog import translate
from app.routers.chrome import ADMIN, chrome
from app.routers.ui_settings import ENV, _csrf_ok, _lang


def register(app: FastAPI, state: Installation) -> None:
    def refused(request: Request) -> Response | None:
        if state.workflow_gate is None:
            return JSONResponse({"code": "ASSIST-API-NOT-FOUND"}, 404)
        if ADMIN not in request.state.caller.roles:
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        return None

    async def page(request: Request) -> Response:
        no = refused(request)
        if no is not None:
            return no
        lang = _lang(request)
        rows, error, status = [], "", 200
        try:
            rows = await state.workflow_gate.flow_list(request.state.caller.subject)
        except (WorkflowError, PermissionError) as exc:
            error, status = message(getattr(exc, "code", "ASSIST-SOURCE-UNAVAILABLE"), lang), 503
        html = ENV.get_template("workflows.html").render(
            **chrome(request, state, "workflows"),
            rows=rows,
            _=lambda text: translate(text, lang),
            lang=lang,
            csrf=request.cookies.get("assist_csrf", ""),
            error=error,
        )
        return HTMLResponse(html, status_code=status)

    async def release(request: Request) -> Response:
        no = refused(request)
        if no is not None:
            return no
        form = dict(await request.form())
        if not _csrf_ok(request, form):
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        # A refusal changes nothing; the page shows the state as it is.
        with contextlib.suppress(WorkflowError, PermissionError):
            await state.workflow_gate.flow_release(
                request.state.caller.subject,
                request.path_params["workflow"],
                on=form.get("on") == "1",
            )
        return RedirectResponse("/workflows", 303)

    app.add_api_route("/workflows", page, methods=["GET"], include_in_schema=False)
    app.add_api_route(
        "/workflows/{workflow}/release", release, methods=["POST"], include_in_schema=False
    )
