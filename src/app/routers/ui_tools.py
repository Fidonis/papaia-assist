"""Pages "Abilities" and "Tool servers" (ADR 0032).

"Abilities" shows every person what their assistant can do for them: mail and
calendar, the workflows they may start, and the tools of the platform's tool
servers the organisation released. "Tool servers" is the administration's
page: it releases single tools, for everyone or for persons it names, who may
also ask. Servers, titles, data classes and effects are those of the platform
catalog (F-ASS-23).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.api.state import Installation
from app.core.platform_tools import ALL, PERSON_ID, PERSONS, ToolError
from app.core.workflow_start import WorkflowError
from app.errors import CATALOG, message
from app.i18n.catalog import translate
from app.routers.chrome import ADMIN, chrome
from app.routers.ui_settings import ENV, _csrf_ok, _lang

_FAILED = (ToolError, WorkflowError, PermissionError)


def _code(exc: Exception) -> str:
    code = str(getattr(exc, "code", ""))
    return code if code in CATALOG else "ASSIST-SOURCE-UNAVAILABLE"


def _titled(row: dict[str, Any], lang: str) -> dict[str, Any]:
    """The catalog's title in the language of the page, where it gives one."""
    titles = row.get("titles")
    return {**row, "title": titles[lang]} if isinstance(titles, dict) and titles.get(lang) else row


def _named(servers: list[dict[str, Any]], lang: str) -> list[dict[str, Any]]:
    return [
        {
            **_titled(s, lang),
            "tools": [_titled(t, lang) for t in s.get("tools", [])],
            "error_text": message(s["error"], lang) if s.get("error") else "",
        }
        for s in servers
    ]


def _back(page: str, exc: Exception | None = None) -> Response:
    return RedirectResponse(page if exc is None else f"{page}?error={_code(exc)}", 303)


def _add(app: FastAPI, path: str, handler: Any, method: str = "POST") -> None:
    app.add_api_route(path, handler, methods=[method], include_in_schema=False)


def _renderer(state: Installation) -> Callable[..., Response]:
    def render(
        request: Request, template: str, active: str, *, status: int = 200, **ctx: Any
    ) -> Response:
        lang = _lang(request)
        asked = request.query_params.get("error", "")
        html = ENV.get_template(template).render(
            **chrome(request, state, active),
            _=lambda text: translate(text, lang),
            lang=lang,
            csrf=request.cookies.get("assist_csrf", ""),
            # Only a code of the catalogue is ever shown, never text from the address.
            error=ctx.pop("error", "") or (message(asked, lang) if asked in CATALOG else ""),
            **ctx,
        )
        return HTMLResponse(html, status_code=status)

    return render


def register(app: FastAPI, state: Installation) -> None:
    render = _renderer(state)
    _register_admin(app, state, render)

    async def abilities(request: Request) -> Response:
        request.scope["route_name"] = "page_abilities"
        lang, person = _lang(request), request.state.caller.subject
        servers: list[dict[str, Any]] | None = None
        workflows: list[dict[str, Any]] | None = None
        error = ""
        if state.tool_gate is not None:
            try:
                servers = _named(await state.tool_gate.tool_mine(person), lang)
            except _FAILED as exc:
                servers, error = [], message(_code(exc), lang)
        if state.workflow_gate is not None:
            try:
                workflows = await state.workflow_gate.flow_mine(person)
            except _FAILED as exc:
                workflows, error = [], message(_code(exc), lang)
        return render(
            request,
            "abilities.html",
            "abilities",
            servers=servers,
            workflows=workflows,
            error=error,
            # Mail and calendar reach the person only through the registry (ADR 0020).
            mail=state.connections is not None,
        )

    async def own(request: Request) -> tuple[dict[str, Any], Response | None]:
        form = dict(await request.form())
        if state.tool_gate is None:
            return form, JSONResponse({"code": "ASSIST-API-NOT-FOUND"}, 404)
        if not _csrf_ok(request, form):
            return form, JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        return form, None

    async def switch(request: Request) -> Response:
        form, no = await own(request)
        if no is not None:
            return no
        try:
            await state.tool_gate.tool_switch(
                request.state.caller.subject,
                request.path_params["server"],
                on=form.get("on") == "1",
            )
        except _FAILED as exc:
            return _back("/abilities", exc)
        return _back("/abilities")

    async def ask(request: Request) -> Response:
        _, no = await own(request)
        if no is not None:
            return no
        caller = request.state.caller
        try:
            await state.tool_gate.tool_request(
                caller.subject,
                caller.name,
                request.path_params["server"],
                request.path_params["tool"],
            )
        except _FAILED as exc:
            return _back("/abilities", exc)
        return _back("/abilities")

    _add(app, "/abilities", abilities, "GET")
    _add(app, "/abilities/{server}/switch", switch)
    _add(app, "/abilities/{server}/{tool}/request", ask)


def _register_admin(  # noqa: PLR0915 - the one page with all its forms
    app: FastAPI, state: Installation, render: Callable[..., Response]
) -> None:
    def admin_only(request: Request) -> Response | None:
        if state.tool_gate is None:
            return JSONResponse({"code": "ASSIST-API-NOT-FOUND"}, 404)
        if ADMIN not in request.state.caller.roles:
            return JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        return None

    async def servers_page(request: Request) -> Response:
        request.scope["route_name"] = "page_toolservers"
        no = admin_only(request)
        if no is not None:
            return no
        lang = _lang(request)
        try:
            rows = _named(await state.tool_gate.tool_list(request.state.caller.subject), lang)
        except _FAILED as exc:
            return render(
                request,
                "toolservers.html",
                "toolservers",
                servers=[],
                error=message(_code(exc), lang),
                status=503,
            )
        # Everyone the tables name: who asked for a tool or was given one.
        known = {
            str(p["person"]): str(p.get("name") or p["person"])
            for srv in rows
            for t in srv.get("tools", [])
            for p in [*t.get("requests", []), *t.get("granted", [])]
        }
        return render(
            request, "toolservers.html", "toolservers", servers=rows, known=sorted(known.items())
        )

    async def admin_form(request: Request) -> tuple[dict[str, Any], Response | None]:
        no = admin_only(request)
        if no is not None:
            return {}, no
        form = dict(await request.form())
        if not _csrf_ok(request, form):
            return form, JSONResponse({"code": "ASSIST-API-FORBIDDEN"}, 403)
        return form, None

    async def release(request: Request) -> Response:
        form, no = await admin_form(request)
        if no is not None:
            return no
        scope = str(form.get("scope", ""))
        try:
            await state.tool_gate.tool_release(
                request.state.caller.subject,
                request.path_params["server"],
                request.path_params["tool"],
                scope=scope if scope in (ALL, PERSONS) else "",
                reads_only=form.get("reads_only") == "1",
            )
        except _FAILED as exc:
            return _back("/toolservers", exc)
        return _back("/toolservers")

    async def person(request: Request) -> Response:
        form, no = await admin_form(request)
        if no is not None:
            return no
        try:
            await state.tool_gate.tool_settle(
                request.state.caller.subject,
                request.path_params["server"],
                request.path_params["tool"],
                request.path_params["person"],
                grant=form.get("grant") == "1",
            )
        except _FAILED as exc:
            return _back("/toolservers", exc)
        return _back("/toolservers")

    async def name(request: Request) -> Response:
        """The administration names a person for a tool released for named persons."""
        form, no = await admin_form(request)
        if no is not None:
            return no
        who = str(form.get("person", "")).strip()
        try:
            if not PERSON_ID.fullmatch(who):
                raise ToolError("ASSIST-TOOLS-UNKNOWN")
            await state.tool_gate.tool_settle(
                request.state.caller.subject,
                request.path_params["server"],
                request.path_params["tool"],
                who,
                grant=True,
            )
        except _FAILED as exc:
            return _back("/toolservers", exc)
        return _back("/toolservers")

    async def forget(request: Request) -> Response:
        form, no = await admin_form(request)
        if no is not None:
            return no
        who = str(form.get("person", ""))
        if who:
            try:
                await state.tool_gate.tool_forget(request.state.caller.subject, who)
            except _FAILED as exc:
                return _back("/toolservers", exc)
        return _back("/toolservers")

    _add(app, "/toolservers", servers_page, "GET")
    _add(app, "/toolservers/persons/forget", forget)
    _add(app, "/toolservers/{server}/{tool}/release", release)
    _add(app, "/toolservers/{server}/{tool}/persons", name)
    _add(app, "/toolservers/{server}/{tool}/persons/{person}", person)
