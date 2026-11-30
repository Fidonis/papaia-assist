"""Transparency page (SE-03, FA-76, SE-34): everything the assistant did for its person.

A revocation here removes the grant at once; running steps end with "grant
missing" at their next use. The memory entries are not listed here: the
person views, corrects and deletes them in the personal area of the platform,
and the page links there (ASS-08-A6, ADR 0043). The page shows the person's
own log of memory operations: what was stored, used, changed, exported and
deleted, and every attempt of someone else to name one of her entries, with
the time and the role, never the content (ASS-10-A2/A3, ADR 0051).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from markupsafe import Markup
from papaia_kit.ui.formats import format_moment, moment_html

from app.api.state import Installation
from app.core.memory_log import ALL, LogLine
from app.errors import message
from app.i18n.catalog import translate
from app.routers.chrome import chrome
from app.routers.ui_settings import ENV, _csrf_ok, _lang


def memory_url(me_url: str) -> str:
    """The memory page of the personal area, or empty without its address."""
    return f"{me_url.rstrip('/')}/memory" if me_url else ""


# What each operation of the log says to the person (source language English).
OPERATION_TEXT = {
    "created": "Stored",
    "used": "Used in an answer",
    "changed": "Changed",
    "exported": "Exported",
    "deleted": "Deleted",
    "refused": "Access refused",
}
ROLE_TEXT = {"assist-admin": "Administration", "assist-member": "Member", "none": "No role"}


def log_rows(lines: list[LogLine], lang: str, zone: str) -> list[dict[str, Any]]:
    """The person's log as rows of the page: time, operation, entry and role; no content."""
    return [
        {
            "operation": line.operation,
            "time": Markup(  # noqa: S704 - built by the kit from a datetime, no input
                moment_html(
                    format_moment(
                        datetime.fromtimestamp(line.at, UTC), kind="log", lang=lang, time_zone=zone
                    )
                )
            ),
            "text": translate(OPERATION_TEXT[line.operation], lang),
            "entry": "" if line.entry == ALL else line.entry,
            "count": line.count,
            "role": translate(ROLE_TEXT[line.role], lang) if line.role else "",
        }
        for line in lines
    ]


def register(app: FastAPI, state: Installation) -> None:
    async def render(request: Request, *, error: str = "", status: int = 200) -> HTMLResponse:
        lang = _lang(request)
        person = request.state.caller.subject
        rows = []
        for g in state.grants.grants_of(person):
            days = sorted(
                {
                    e.facts["day"]
                    for e in state.chain.entries
                    if e.kind == "grant.used" and e.facts.get("grant") == g.grant_id
                }
            )
            rows.append({"id": g.grant_id, "target": g.target, "days": days})
        # With shared state the chat's reads and actions come from assist-db (ADR 0019).
        shared = state.shared
        lines = await shared.memory_log(person) if shared else []
        exchanges = [
            {
                "intent": x.intent,
                "sender": x.sender,
                "receiver": x.receiver,
                "asked": x.asked,
                "answer": x.answer,
            }
            for x in state.exchanges.view_for(person)
        ]
        html = ENV.get_template("transparency.html").render(
            **chrome(request, state, "transparency"),
            _=lambda text: translate(text, lang),
            lang=lang,
            csrf=request.cookies.get("assist_csrf", ""),
            error=error,
            grants=rows,
            reads=await shared.reads(person) if shared else state.reads.of(person),
            memory_url=memory_url(state.me_url),
            memory_log=log_rows(lines, lang, state.zone),
            actions=await shared.actions(person) if shared else state.actions.of(person),
            exchanges=exchanges,
            # The dialog step of "Revoke": only the id of a listed grant opens it.
            revoke=request.query_params.get("revoke", ""),
        )
        return HTMLResponse(html, status)

    async def show(request: Request) -> Response:
        request.scope["route_name"] = "page_transparency"
        return await render(request)

    async def revoke(request: Request) -> Response:
        request.scope["route_name"] = "page_transparency_revoke"
        form = dict(await request.form())
        lang = _lang(request)
        if not _csrf_ok(request, form):
            return await render(request, error=message("ASSIST-API-FORBIDDEN", lang), status=403)
        person = request.state.caller.subject
        gid = str(form.get("grant", ""))
        if gid not in {g.grant_id for g in state.grants.grants_of(person)}:
            return await render(request, error=message("ASSIST-API-NOT-FOUND", lang), status=404)
        state.grants.revoke(gid, by=person)
        return RedirectResponse("/transparency", 303)

    app.add_api_route("/transparency", show, methods=["GET"], include_in_schema=False)
    app.add_api_route("/transparency/revoke", revoke, methods=["POST"], include_in_schema=False)
