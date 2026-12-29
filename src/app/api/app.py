"""assist-api: the REST surface (AR-15) with sign-in on every route (SE-56)."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from app.api import me_v2, personal
from app.api.approvals import NOTIFY_PATH
from app.api.auth import AuthError, Caller, Verifier
from app.api.operations import BY_NAME
from app.api.sessions import Opened
from app.api.signin import PATHS as SIGNIN_PATHS
from app.api.signin import SESSION_COOKIE, WebSignIn
from app.api.state import Installation, SettingsError
from app.auth.delegations import PURPOSES as DELEGATION_PURPOSES
from app.auth.realm import effect_of
from app.core import memory_log, usage
from app.core import occasions as occ
from app.core import personal_settings as ps
from app.core import reminders as rem
from app.core import run_occasions as runs
from app.core.assistants import AssistantError, AssistantSpec, validate_assistant
from app.core.due_event import PATH as DUE_PATH
from app.core.flow_notice import PATH as FLOW_NOTICE_PATH
from app.core.platform_tools import ToolError
from app.core.stops import SCOPES
from app.core.studio_notice import PATH as STUDIO_NOTICE_PATH
from app.errors import message
from app.routers import (
    api_channel_test,
    api_due,
    api_flow_notice,
    api_studio_notice,
    channel_erasure,
    ui_chat,
    ui_connections,
    ui_delegation,
    ui_kit,
    ui_rooms,
    ui_settings,
    ui_tools,
    ui_transparency,
    ui_workflows,
)
from app.routers.channel_erasure import PATH as ERASURE_PATH
from app.routers.ui_chat import CHANNEL_PATHS
from app.routers.ui_signin import register as register_signin
from app.routers.ui_signin import set_session_cookie
from app.tracing import HEADER, correlation_id

Handler = Callable[[Request, Caller], Awaitable[Response]]
STATIC = Path(__file__).resolve().parent.parent / "static"


class ApiError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def _lang(request: Request) -> str:
    accept = request.headers.get("Accept-Language", "")
    return "de" if accept.lower().startswith("de") else "en"


# Files of the state page "no access" (kit assets, logo, module stylesheet).
# Requests that draw no frame: files and the window's redraw count nothing.
UNCOUNTED = ("/static/", "/_kit/", "/chat/lines", "/chat/events")
_STATE_ASSET = re.compile(
    r"/_kit/(?:[0-9]+\.[0-9]+\.[0-9]+/(?:css|js|icons|fonts)/[A-Za-z0-9._-]+|brand/logo)"
    r"|/static/assist\.css"
)


# Why a sign-in does not count, besides 401: a new sign-in changes neither.
REFUSED = {403: "ASSIST-API-FORBIDDEN", 503: "ASSIST-API-UNAVAILABLE"}


def _error(request: Request, status: int, code: str) -> JSONResponse:
    # The module API of the personal area answers in the contract's error format.
    contract = me_v2.route_error(request.url.path, status, code)
    if contract is not None:
        return contract
    body = {"code": code, "message": message(code, _lang(request))}
    # The routes of the personal settings area also name the contract's code.
    if personal.contract_route(request.url.path) and code in personal.CONTRACT_CODES:
        body["contract_code"] = personal.CONTRACT_CODES[code]
    return JSONResponse(body, status)


class AssistantIn(BaseModel):
    name: str
    principal: str
    responsible: str


class StopIn(BaseModel):
    """A stop as the administration sets it; nothing else is taken (SE-24)."""

    model_config = ConfigDict(extra="forbid", strict=True)
    scope: str = Field(max_length=32)
    value: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$")


class OwnStopIn(BaseModel):
    """The person's own stop: the person is the caller, never a field."""

    model_config = ConfigDict(extra="forbid", strict=True)


# Operations of the stops: a refusal of the role is in the protocol too (ASS-34-A6).
STOP_AUDIT = {
    "stops_set": ("stop_set", "write"),
    "stops_lift": ("stop_lift", "delete"),
    "own_stop_set": ("stop_set", "write"),
    "own_stop_lift": ("stop_lift", "delete"),
}


class ProfileIn(BaseModel):
    profile: str


class ReminderIn(BaseModel):
    """A reminder as the person words it: the text and a sentence of time, nothing else."""

    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(max_length=rem.TEXT_MAX)
    when: str = Field(max_length=200)


class OccasionIn(BaseModel):
    """A rule on an occasion: the person's text, the ids of the condition, once or every time."""

    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(max_length=rem.TEXT_MAX)
    condition: dict[str, int | None] = Field(max_length=3)
    mode: str = Field(max_length=16)


class RunIn(BaseModel):
    """A rule on the end of a Flow run: the person's text and the run's number (ADR 0066)."""

    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(max_length=rem.TEXT_MAX)
    run: str = Field(pattern=r"^[1-9][0-9]{0,18}$")


class ReminderActIn(BaseModel):
    """One action of a card: the version it was read at and, to move it, the new time."""

    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=1, le=2**31 - 1)
    when: str | None = Field(default=None, max_length=200)
    due_at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
    text: str | None = Field(default=None, max_length=rem.TEXT_MAX)
    repeat: str | None = Field(default=None, max_length=64)


# Status of each refusal of a reminder action (ASS-18).
REMINDER_STATUS = {
    "ASSIST-REMINDER-UNKNOWN": 404,
    "ASSIST-REMINDER-ACTION": 404,
    "ASSIST-REMINDER-STALE": 412,
    "ASSIST-REMINDER-NOT-NOW": 409,
}
REMINDER_ID = re.compile(r"[0-9a-f]{32}")

CSRF_COOKIE = "assist_csrf"
# Personal values and exports are never kept by a cache on the way.
NO_STORE = {"Cache-Control": "no-store"}
# Every page loads its scripts, stylesheets, fonts, images and icons from the
# module's own origin (ASS-38-A3): the browser refuses anything from another host,
# even when a template, a catalog entry or a stylesheet named one. Navigation to
# other modules and the sign-in redirect stay free; inline images serve the
# kit's icons. A response that set its own, stricter policy keeps it.
PAGE_POLICY = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'"
# Delegation ids of the gate: 32 hex digits (uuid4().hex).
DELEGATION_ID = re.compile(r"[0-9a-f]{32}")


def _query(name: str, description: str, **schema: Any) -> dict[str, Any]:
    return {
        "name": name,
        "in": "query",
        "required": False,
        "description": description,
        "schema": {"type": "string", **schema},
    }


# The report's parameters in the OpenAPI document: none names or selects a person.
USAGE_OPENAPI: dict[str, Any] = {
    "summary": "Usage as sums per period, function and catalog entry",
    "description": "Closed periods only: days up to yesterday and ended months (UTC). "
    "Cells of fewer than five different persons are shown as '< 5'; "
    "a filter of fewer than five is refused with ASSIST-USAGE-TOO-FEW.",
    "parameters": [
        _query("from", "First day (YYYY-MM-DD)", format="date"),
        _query("to", "Last day (YYYY-MM-DD) of a closed day or month", format="date"),
        _query("per", "Period of a row", enum=list(usage.PER)),
        _query("function", "Function", enum=list(usage.FUNCTIONS)),
        _query("item", "Catalog entry <server>/<tool>, only with tool_calls"),
    ],
}


def _stop_audit(
    state: Installation, request: Request, caller: Caller, name: str, refused: str | None
) -> None:
    """One `papaia.audit/1` row per set, lift or refused attempt, with person and time."""
    operation, effect = STOP_AUDIT[name]
    state.audit.operation(
        sub=caller.subject,
        operation=operation,
        effect=effect,
        catalog_id=None,
        correlation_id=request.state.correlation_id,
        refused=refused,
    )


def _form_token(request: Request) -> str | None:
    """Hand a signed-in page its form token once (double submit, SE-56).

    The token is added to the request, so the page renders its forms with it,
    and goes out as a cookie with the response. A form is accepted only when its
    field equals the cookie; another site can read neither.
    """
    if request.cookies.get(CSRF_COOKIE):
        return None
    token = secrets.token_urlsafe(32)
    headers = [(k, v) for k, v in request.scope["headers"] if k != b"cookie"]
    jar = "; ".join([*(f"{k}={v}" for k, v in request.cookies.items()), f"{CSRF_COOKIE}={token}"])
    request.scope["headers"] = [*headers, (b"cookie", jar.encode())]
    request.__dict__.pop("_cookies", None)
    return token


async def _page_session(
    request: Request, signin: WebSignIn | None, state: Installation, cid: str
) -> Opened | None:
    """The session of a page request, from the opaque id in its cookie (ADR 0061).

    Pages sign in with the session cookie, the REST surface only with a bearer
    token, so a cookie never authorises an API write. The cookie holds the id
    of a session on the server, never a token; without the sign-in there is no
    session and the cookie signs nobody in.
    """
    cookie = request.cookies.get(SESSION_COOKIE, "")
    if signin is None or not cookie or request.url.path.startswith("/api/"):
        return None
    return await signin.sessions.open(cookie, audit=state.audit, correlation_id=cid)


def _stamp(response: Response, cid: str) -> None:
    """The correlation id on every answer, the page policy on every page (ASS-38-A3)."""
    response.headers[HEADER] = cid
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers.setdefault("Content-Security-Policy", PAGE_POLICY)


def _still(
    verifier: Verifier,
    signin: WebSignIn | None,
    *,
    token: str,
    caller: Caller,
    session: Opened | None,
    request: Request,
) -> Callable[[], Awaitable[bool]]:
    """Whether the request's sign-in still holds for the same person, asked anew.

    The token is checked again (its end, a session ended at the identity
    provider), and a page's session must still be on the server without a
    refresh; otherwise the open request stops and the browser signs in again
    with its next request.
    """
    cookie = request.cookies.get(SESSION_COOKIE, "")
    session_id = (session.renewed or cookie) if session is not None else ""

    async def still() -> bool:
        try:
            again = verifier.verify(token, effect="read", correlation_id=None)
        except AuthError:
            return False
        if again.subject != caller.subject:
            return False
        if session is not None and signin is not None:
            return await signin.sessions.alive(session_id)
        return True

    return still


def _hand_renewed(response: Response, signin: WebSignIn | None, session: Opened | None) -> None:
    """A refresh rotated the session: the browser gets the new id, the old one is gone."""
    if signin is not None and session is not None and session.renewed is not None:
        set_session_cookie(response, signin, session.renewed, session.max_age)


def create_app(  # noqa: C901, PLR0915
    state: Installation, verifier: Verifier, *, signin: WebSignIn | None = None
) -> FastAPI:
    app = FastAPI(
        title="assist-api", version="0.2.0", openapi_url=None, docs_url=None, redoc_url=None
    )

    def _stop_row(request: Request, caller: Caller, name: str, refused: str | None = None) -> None:
        _stop_audit(state, request, caller, name, refused)

    @app.middleware("http")
    async def sign_in_and_trace(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        cid = correlation_id(request.headers.get(HEADER))
        start = time.perf_counter()
        auth = request.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ") if auth.startswith("Bearer ") else ""
        caller: Caller | None = None
        refused = 401
        own_check = request.url.path in CHANNEL_PATHS or request.url.path in {
            NOTIFY_PATH,
            FLOW_NOTICE_PATH,
            STUDIO_NOTICE_PATH,
            DUE_PATH,
            ERASURE_PATH,
        }
        sign_in = signin is not None and request.url.path in SIGNIN_PATHS
        session = None
        if not token and not own_check and not sign_in:
            session = await _page_session(request, signin, state, cid)
            token = session.token if session is not None else ""
        # Routes with their own check and the sign-in itself never read a session.
        if token and not own_check and not sign_in:
            try:
                caller = verifier.verify(
                    token, effect=effect_of(request.method), correlation_id=cid
                )
            except AuthError as exc:
                caller, refused = None, exc.status
        page = not request.url.path.startswith("/api/")
        if own_check:
            # Channel answers of assist-core, notifications of the identity
            # provider, of Flow and of Studio: each checked by its own signature,
            # not by a sign-in. Without its secret a route of these does not exist.
            request.state.correlation_id = cid
            response: Response = await call_next(request)
        elif sign_in:
            # The sign-in itself: Keycloak authenticates, the callback checks
            # state and PKCE before a session exists.
            request.state.correlation_id = cid
            response = await call_next(request)
        elif caller is None and refused == 403 and _STATE_ASSET.fullmatch(request.url.path):  # noqa: PLR2004
            # What the state page "no access" loads: the kit's files, the logo and the
            # module's stylesheet, the same for everyone and without data of a person.
            request.state.correlation_id = cid
            response = (
                await call_next(request)
                if request.method == "GET"
                else _error(request, 403, "ASSIST-API-FORBIDDEN")
            )
        elif caller is None and refused == 403 and page and request.method == "GET":  # noqa: PLR2004
            # A page for a person signed in without a module role: the kit's state page.
            response = ui_kit.no_access_page(request, state, cid)
        elif caller is None and refused in REFUSED:
            # Signed in, but without a module role or an effect the allow list releases;
            # or sign-ins cannot be checked now, and a new one would not help.
            response = _error(request, refused, REFUSED[refused])
        elif caller is None and signin is not None and page and request.method == "GET":
            target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            response = RedirectResponse(f"/signin?{urlencode({'next': target})}", 303)
        elif caller is None:
            response = _error(request, 401, "ASSIST-API-UNAUTHENTICATED")
            response.headers["WWW-Authenticate"] = "Bearer"
        else:
            request.state.caller = caller
            if caller.email:
                # The address for the mail channel, as the identity provider verified it.
                state.addresses.keep(caller.subject, caller.email)
            # The page "Connections" calls the registry with the person's own session;
            # a request that stays open asks again before each event (ASS-42-A2).
            request.state.token, request.state.still_signed_in = (
                token,
                _still(
                    verifier, signin, token=token, caller=caller, session=session, request=request
                ),
            )
            request.state.correlation_id = cid
            fresh = await _page(request, caller.subject) if page else None
            response = await call_next(request)
            if fresh is not None:
                response.set_cookie(
                    CSRF_COOKIE,
                    fresh,
                    path="/",
                    httponly=True,
                    samesite="strict",
                    secure=signin.secure if signin is not None else False,
                )
        _hand_renewed(response, signin, session)
        _stamp(response, cid)
        state.spans.append(
            {
                "correlation_id": cid,
                "name": request.scope.get("route_name", "unrouted"),
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000, 3),
            }
        )
        return response

    async def _page(request: Request, person: str) -> str | None:
        """Before a page: her unread deliveries for the frame's row of the
        conversation (ASS-42-A1), and the form token the page needs."""
        if request.method == "GET" and not request.url.path.startswith(UNCOUNTED):
            try:
                request.state.unread = len(await state.chat.unread(person))
            except Exception:  # noqa: BLE001 - a count that cannot be read is shown as none
                request.state.unread = 0
        return _form_token(request)

    def operation(
        name: str,
        *,
        status: int = 200,
        conditional: bool = False,
        openapi_extra: dict[str, Any] | None = None,
    ) -> Callable[[Handler], Handler]:
        op = BY_NAME[name]

        def wrap(fn: Handler) -> Handler:
            async def endpoint(request: Request) -> Response:
                request.scope["route_name"] = name
                caller: Caller = request.state.caller
                if op.role not in caller.roles:
                    if name in STOP_AUDIT:
                        _stop_row(request, caller, name, refused="ASSIST-API-FORBIDDEN")
                    return _error(request, 403, "ASSIST-API-FORBIDDEN")
                try:
                    # A conditional write carries the version it replaces
                    # (If-Match); repeating it changes nothing a second time.
                    if op.method == "GET" or conditional:
                        return await fn(request, caller)
                    return await _idempotent(request, caller, fn, status)
                except ApiError as exc:
                    return _error(request, exc.status, exc.code)

            app.add_api_route(
                op.path,
                endpoint,
                methods=[op.method],
                operation_id=op.name,
                status_code=status,
                name=name,
                openapi_extra=openapi_extra,
            )
            return fn

        return wrap

    async def _idempotent(request: Request, caller: Caller, fn: Handler, status: int) -> Response:
        key = request.headers.get("Idempotency-Key")
        if not key:
            return _error(request, 428, "ASSIST-API-IDEMPOTENCY-MISSING")
        body = await request.body()
        fingerprint = hashlib.sha256(
            request.method.encode() + request.url.path.encode() + b"\0" + body
        ).hexdigest()
        seen = state.idempotency.get((caller.subject, key))
        if seen is not None:
            if seen[0] != fingerprint:
                return _error(request, 409, "ASSIST-API-IDEMPOTENCY")
            return _replay(seen[1], seen[2])
        response = await fn(request, caller)
        if response.status_code < 400:  # noqa: PLR2004
            content = json.loads(bytes(response.body)) if response.body else None
            state.idempotency[(caller.subject, key)] = (
                fingerprint,
                response.status_code,
                content,
            )
        return response

    def _replay(status: int, content: Any) -> Response:
        if content is None:
            return Response(status_code=status)
        return JSONResponse(content, status)

    async def _json(request: Request, model: type[BaseModel]) -> Any:
        try:
            return model.model_validate_json(await request.body())
        except ValueError:
            raise ApiError(422, "ASSIST-API-INVALID") from None

    def _entry(reg_id: str) -> dict[str, Any]:
        r = state.assistants[reg_id]
        return {
            "id": r.id,
            "name": r.spec.name,
            "principal": r.spec.principal,
            "responsible": r.spec.responsible,
            "changes": r.changes,
            "incidents": r.incidents,
        }

    @operation("installation_show")
    async def installation_show(request: Request, caller: Caller) -> Response:
        return JSONResponse(
            {
                "assistants": len(state.assistants),
                "channels": list(state.channels),
                "mail_access": state.mail_access,
                "group_mode": state.group_mode,
                "ceilings": {e.value: lvl for e, lvl in state.ceilings.by_class.items()},
            }
        )

    @operation("assistants_list")
    async def assistants_list(request: Request, caller: Caller) -> Response:
        return JSONResponse([_entry(i) for i in state.assistants])

    @operation("assistants_create", status=201)
    async def assistants_create(request: Request, caller: Caller) -> Response:
        body: AssistantIn = await _json(request, AssistantIn)
        spec = AssistantSpec(body.name, body.principal, body.responsible)
        try:
            validate_assistant(spec)
        except AssistantError as exc:
            raise ApiError(422, exc.code) from exc
        reg = state.register(spec, by=caller.subject)
        return JSONResponse(_entry(reg.id), 201)

    @operation("assistants_show")
    async def assistants_show(request: Request, caller: Caller) -> Response:
        aid = request.path_params["assistant_id"]
        if aid not in state.assistants:
            raise ApiError(404, "ASSIST-API-NOT-FOUND")
        return JSONResponse(_entry(aid))

    async def _active_stops() -> frozenset[tuple[str, str]]:
        """The stops of this process and those in assist-db (F-ASS-29)."""
        found = set(state.stops.active())
        if state.stop_store is not None:
            found |= set(await state.stop_store.active())
        return frozenset(found)

    async def _set_stop(
        request: Request, caller: Caller, scope: str, value: str, name: str
    ) -> None:
        # assist-db first: assist-core and assist-gate read the stop there.
        if state.stop_store is not None:
            await state.stop_store.set(scope, value, by=caller.subject)
        if (scope, value) not in state.stops.active():
            state.stops.set(scope, value, by=caller.subject)
        _stop_row(request, caller, name)

    async def _lift_stop(
        request: Request, caller: Caller, scope: str, value: str, name: str
    ) -> Response | None:
        if (scope, value) not in await _active_stops():
            raise ApiError(404, "ASSIST-API-NOT-FOUND")
        if not ps.fresh(caller.auth_time, now=time.time()):
            # Lifting is a sensitive change: a sign-in of at most five minutes ago.
            return _step_up(request)
        if state.stop_store is not None:
            await state.stop_store.lift(scope, value, by=caller.subject)
        state.stops.lift(scope, value, by=caller.subject)
        _stop_row(request, caller, name)
        return None

    @operation("stops_list")
    async def stops_list(request: Request, caller: Caller) -> Response:
        return JSONResponse([{"scope": s, "value": v} for s, v in sorted(await _active_stops())])

    @operation("stops_set", status=201)
    async def stops_set(request: Request, caller: Caller) -> Response:
        body: StopIn = await _json(request, StopIn)
        if body.scope not in SCOPES:
            raise ApiError(422, "ASSIST-API-INVALID")
        await _set_stop(request, caller, body.scope, body.value, "stops_set")
        return JSONResponse({"scope": body.scope, "value": body.value}, 201)

    @operation("stops_lift", status=204)
    async def stops_lift(request: Request, caller: Caller) -> Response:
        p = request.path_params
        refused = await _lift_stop(request, caller, p["scope"], p["value"], "stops_lift")
        return refused or Response(status_code=204)

    @operation("own_stop_show")
    async def own_stop_show(request: Request, caller: Caller) -> Response:
        return JSONResponse({"stopped": ("person", caller.subject) in await _active_stops()})

    @operation("own_stop_set", status=201)
    async def own_stop_set(request: Request, caller: Caller) -> Response:
        await _json(request, OwnStopIn)
        await _set_stop(request, caller, "person", caller.subject, "own_stop_set")
        return JSONResponse({"stopped": True}, 201)

    @operation("own_stop_lift", status=204)
    async def own_stop_lift(request: Request, caller: Caller) -> Response:
        refused = await _lift_stop(request, caller, "person", caller.subject, "own_stop_lift")
        return refused or Response(status_code=204)

    @operation("usage_report", openapi_extra=USAGE_OPENAPI)
    async def usage_report(request: Request, caller: Caller) -> Response:
        """Sums per period and function over at least five persons (ASS-37, ADR 0056)."""
        raw = request.query_params
        if len(raw.multi_items()) != len(raw):
            raise ApiError(422, "ASSIST-API-INVALID")
        try:
            q = usage.parse_query(dict(raw), today=state.clock().astimezone(UTC).date())
            body = usage.report(await state.usage.cells(*usage.fetch_range(q)), q)
        except usage.UsageError as exc:
            raise ApiError(422, exc.code) from None
        return JSONResponse(body, headers=NO_STORE)

    @operation("governance_verify")
    async def governance_verify(request: Request, caller: Caller) -> Response:
        state.chain.verify()
        return JSONResponse({"entries": len(state.chain.entries), "intact": True})

    def _step_up(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "code": "step_up_required",
                "contract_code": "step_up_required",
                "max_age": ps.STEP_UP_MAX_AGE,
                "message": message("ASSIST-SETTINGS-STEP-UP", _lang(request)),
            },
            403,
        )

    def _stale(request: Request, person: str) -> Response | None:
        """412 when the request names a version that is no longer current."""
        sent = request.headers.get("If-Match")
        current = state.settings_etag(person)
        if sent is None or sent.strip() == current:
            return None
        response = _error(request, 412, "ASSIST-SETTINGS-STALE")
        response.headers["ETag"] = current
        return response

    def _settings(person: str) -> JSONResponse:
        return JSONResponse(
            state.settings_for(person), headers={"ETag": state.settings_etag(person)}
        )

    @operation("settings_show")
    async def settings_show(request: Request, caller: Caller) -> Response:
        await state.load_settings(caller.subject)
        return _settings(caller.subject)

    @operation("settings_change")
    async def settings_change(request: Request, caller: Caller) -> Response:
        try:
            body = json.loads(await request.body())
        except ValueError:
            raise ApiError(422, "ASSIST-API-INVALID") from None
        if not isinstance(body, dict):
            raise ApiError(422, "ASSIST-API-INVALID")
        person = caller.subject
        await state.load_settings(person)
        if (stale := _stale(request, person)) is not None:
            return stale
        try:
            checked = state.validate_settings(body)
        except SettingsError as exc:
            raise ApiError(422, exc.code) from exc
        if state.widens(person, checked) and not ps.fresh(caller.auth_time, now=time.time()):
            return _step_up(request)
        state.change_settings(person, checked)
        await state.store_settings(person)
        return _settings(person)

    @operation("settings_profile")
    async def settings_profile(request: Request, caller: Caller) -> Response:
        body: ProfileIn = await _json(request, ProfileIn)
        person = caller.subject
        await state.load_settings(person)
        if (stale := _stale(request, person)) is not None:
            return stale
        try:
            profile = state.profile_settings(body.profile)
        except SettingsError as exc:
            raise ApiError(422, exc.code) from exc
        if state.widens(person, profile) and not ps.fresh(caller.auth_time, now=time.time()):
            return _step_up(request)
        state.apply_start_profile(person, body.profile)
        await state.store_settings(person)
        return _settings(person)

    @operation("personal_settings_show")
    async def personal_settings_show(request: Request, caller: Caller) -> Response:
        await state.load_settings(caller.subject)
        return JSONResponse(personal.read_all(state, caller.subject), headers=NO_STORE)

    @operation("personal_settings_set", conditional=True)
    async def personal_settings_set(request: Request, caller: Caller) -> Response:
        group = request.path_params["group"]
        if group not in ps.GROUPS:
            raise ApiError(404, "ASSIST-API-NOT-FOUND")
        try:
            body = json.loads(await request.body())
        except ValueError:
            body = None
        person = caller.subject
        await state.load_settings(person)
        before = personal.view(state, person, group)
        sent = request.headers.get("If-Match")
        if not sent:
            raise ApiError(428, "ASSIST-SETTINGS-IF-MATCH")
        if sent.strip() != before["etag"]:
            response = _error(request, 412, "ASSIST-SETTINGS-STALE")
            response.headers["ETag"] = before["etag"]
            return response
        if not isinstance(body, dict):
            return _error(request, 400, "ASSIST-API-INVALID")
        change, problems = personal.check(state, group, body)
        if problems:
            lang = _lang(request)
            invalid = _error(request, 422, "ASSIST-SETTINGS-INVALID")
            return JSONResponse(
                {
                    **json.loads(bytes(invalid.body)),
                    "errors": [
                        {"pointer": p, "code": e, "module_code": c, "message": message(c, lang)}
                        for p, c, e in problems
                    ],
                },
                422,
            )
        widening = ps.widens(before["values"], body)
        if (
            ps.GROUPS[group].sensitive
            and widening
            and not ps.fresh(caller.auth_time, now=time.time())
        ):
            return _step_up(request)
        try:
            state.change_settings(person, change)
        except SettingsError as exc:
            raise ApiError(422, exc.code) from exc
        await state.store_settings(person)
        after = personal.view(state, person, group)
        return JSONResponse(after, headers={**NO_STORE, "ETag": after["etag"]})

    async def _export(request: Request, caller: Caller) -> dict[str, Any]:
        if state.exporter is None:
            raise ApiError(503, "ASSIST-DATA-UNAVAILABLE")
        # Always the person of the token: nobody exports for someone else (DS-06).
        exported: dict[str, Any] = await state.exporter(caller.subject)
        return exported

    @operation("data_summary")
    async def data_summary(request: Request, caller: Caller) -> Response:
        tables = (await _export(request, caller)).get("tables", {})
        return JSONResponse(
            {
                "contract": ps.CONTRACT,
                "categories": ps.summary_categories(tables),
                "erasure": ps.ERASURE,
            },
            headers=NO_STORE,
        )

    @operation("data_export")
    async def data_export(request: Request, caller: Caller) -> Response:
        exported = await _export(request, caller)
        # The person's log names the export with the count of entries (ADR 0051).
        entries = (exported.get("tables") or {}).get(memory_log.COLLECTION) or []
        written = memory_log.by_person(
            memory_log.EXPORTED,
            sub=caller.subject,
            azp=caller.azp,
            correlation_id=str(request.state.correlation_id),
            at=time.time(),
            count=len(entries),
        )
        if state.shared is not None:
            await state.shared.log_memory(caller.subject, [written])
        else:
            state.audit(written.event)
        return JSONResponse(exported, headers=NO_STORE)

    # Delegations held by assist-gate, for "In meinem Namen" in Mein Bereich (ADR 0039).
    # Revoking needs no fresh sign-in; the gate revokes per purpose (RFC 7009).
    def _holder() -> Any:
        if state.delegation is None:
            raise ApiError(404, "ASSIST-DELEGATION-UNAVAILABLE")
        return state.delegation

    def _question(request: Request, q: rem.Question) -> Response:
        return JSONResponse({"code": q.code, "message": q.message(_lang(request))}, 422)

    @operation("reminders_propose")
    async def reminders_propose(request: Request, caller: Caller) -> Response:
        """The card "Erinnerung anlegen?" with the resolved moment; nothing is stored."""
        body: ReminderIn = await _json(request, ReminderIn)
        card = rem.propose(body.text, body.when, now=state.clock(), zone=ZoneInfo(state.zone))
        if isinstance(card, rem.Question):
            return _question(request, card)
        return JSONResponse({"card": card.as_dict(_lang(request))}, headers=NO_STORE)

    @operation("reminders_create", status=201)
    async def reminders_create(request: Request, caller: Caller) -> Response:
        """Saving after confirmation (ASS-13): the card with Ändern and Absagen."""
        body: ReminderIn = await _json(request, ReminderIn)
        try:
            card = await rem.create(
                state.reminders,
                caller.subject,
                body.text,
                body.when,
                now=state.clock(),
                zone=ZoneInfo(state.zone),
                max_active=state.reminders_max_active,
                recurring=state.reminders_recurring,
            )
        except rem.ReminderError:
            # ASS-13-A5: the fixed notice with the limit and the way to the list.
            notice = rem.limit_notice(_lang(request), state.reminders_max_active)
            return JSONResponse(notice, 409)
        if isinstance(card, rem.Question):
            return _question(request, card)
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=request.state.correlation_id,
            client=caller.azp,
            operation="reminder_create",
            effect="write",
        )
        await usage.count(state.usage, state.clock(), usage.REMINDERS, "", caller.subject)
        return JSONResponse({"card": card.as_dict(_lang(request))}, 201, headers=NO_STORE)

    async def _occasion_card(request: Request, caller: Caller) -> occ.OccasionCard | Response:
        """The card of a rule, with names the archive lists for the person (F-ASS-13)."""
        gate, archive = state.occasion_gate, state.occasion_archive
        if gate is None or not archive:
            raise ApiError(404, "ASSIST-OCCASION-UNAVAILABLE")
        body: OccasionIn = await _json(request, OccasionIn)
        lang = _lang(request)
        try:
            names = await gate.occasion_names(caller.subject, archive)
        except occ.OccasionHeldError:
            # The authorisation card comes first; the rule is saved after it.
            notice = {
                "code": "ASSIST-OCCASION-HELD",
                "message": message("ASSIST-OCCASION-HELD", lang),
            }
            return JSONResponse({**notice, "link": "assistant:delegation"}, 409)
        except occ.OccasionGoneError:
            raise ApiError(404, "ASSIST-OCCASION-UNAVAILABLE") from None
        except ToolError:
            raise ApiError(503, "ASSIST-TOOLS-UNREACHABLE") from None
        card = occ.propose(
            body.text,
            body.condition,
            body.mode,
            names,
            catalog_id=archive,
            lang=lang,
            check_s=state.occasion_check_s,
        )
        if isinstance(card, rem.Question):
            return _question(request, card)
        return card

    @operation("reminders_occasion_propose")
    async def reminders_occasion_propose(request: Request, caller: Caller) -> Response:
        """The card "Erinnerung anlegen?" with the checked condition; nothing is stored."""
        card = await _occasion_card(request, caller)
        if isinstance(card, Response):
            return card
        return JSONResponse({"card": card.as_dict(_lang(request))}, headers=NO_STORE)

    @operation("reminders_occasion_create", status=201)
    async def reminders_occasion_create(request: Request, caller: Caller) -> Response:
        """Saving after confirmation (ASS-15): the first check comes one interval later."""
        card = await _occasion_card(request, caller)
        if isinstance(card, Response):
            return card
        try:
            saved = await occ.create(
                state.reminders,
                caller.subject,
                card,
                now=state.clock(),
                zone=ZoneInfo(state.zone),
                max_active=state.reminders_max_active,
            )
        except rem.ReminderError:
            notice = rem.limit_notice(_lang(request), state.reminders_max_active)
            return JSONResponse(notice, 409)
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=request.state.correlation_id,
            client=caller.azp,
            operation="reminder_occasion_create",
            effect="write",
            object_ref={"type": "reminder", "id": saved.id},
        )
        await usage.count(state.usage, state.clock(), usage.REMINDERS, "", caller.subject)
        return JSONResponse({"card": saved.as_dict(_lang(request))}, 201, headers=NO_STORE)

    @operation("reminders_run_create", status=201)
    async def reminders_run_create(request: Request, caller: Caller) -> Response:
        """A rule on the end of a Flow run (ASS-15-A4): waits for Flow's signed notice."""
        if not state.flow_notice_secret:
            # Without Flow's notices no run is ever reported as ended.
            raise ApiError(404, "ASSIST-OCCASION-RUN-UNAVAILABLE")
        body: RunIn = await _json(request, RunIn)
        lang = _lang(request)
        card = runs.propose(body.text, body.run, lang=lang)
        if isinstance(card, rem.Question):
            return _question(request, card)
        try:
            saved = await runs.create(
                state.reminders,
                caller.subject,
                card,
                now=state.clock(),
                zone=ZoneInfo(state.zone),
                max_active=state.reminders_max_active,
            )
        except rem.ReminderError:
            notice = rem.limit_notice(lang, state.reminders_max_active)
            return JSONResponse(notice, 409)
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=request.state.correlation_id,
            client=caller.azp,
            operation="reminder_run_create",
            effect="write",
            object_ref={"type": "reminder", "id": saved.id},
        )
        await usage.count(state.usage, state.clock(), usage.REMINDERS, "", caller.subject)
        return JSONResponse({"card": saved.as_dict(lang)}, 201, headers=NO_STORE)

    @operation("reminders_list")
    async def reminders_list(request: Request, caller: Caller) -> Response:
        """Every reminder of the person with state, next due, last delivery and actions."""
        lang = _lang(request)
        listed = await state.reminders.listing(caller.subject)
        return JSONResponse({"reminders": [rem.view(r, lang) for r in listed]}, headers=NO_STORE)

    @operation("reminders_act")
    async def reminders_act(request: Request, caller: Caller) -> Response:
        """One action of a card (ASS-18): change, postpone, cancel, snooze, done, restore."""
        rid, action = request.path_params["reminder_id"], request.path_params["action"]
        if not REMINDER_ID.fullmatch(rid) or action not in rem.ACTIONS:
            raise ApiError(404, "ASSIST-API-NOT-FOUND")
        body: ReminderActIn = await _json(request, ReminderActIn)
        if body.repeat is not None and not rem.valid_rule(body.repeat):
            raise ApiError(422, "ASSIST-API-INVALID")
        due_at = None
        if body.due_at is not None:
            try:
                due_at = datetime.strptime(body.due_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            except ValueError:
                raise ApiError(422, "ASSIST-API-INVALID") from None
        try:
            changed = await rem.act(
                state.reminders,
                caller.subject,
                rid,
                action,
                version=body.version,
                now=state.clock(),
                when=body.when,
                due_at=due_at,
                text=body.text,
                recurrence=body.repeat,
                recurring=state.reminders_recurring,
                keep_days=state.reminders_keep_days,
            )
        except rem.ReminderError as exc:
            raise ApiError(REMINDER_STATUS.get(exc.code, 422), exc.code) from None
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=request.state.correlation_id,
            client=caller.azp,
            operation=f"reminder_{action}",
            effect="write",
            object_ref={"type": "reminder", "id": rid},
        )
        return JSONResponse({"reminder": rem.view(changed, _lang(request))}, headers=NO_STORE)

    @operation("delegations_list")
    async def delegations_list(request: Request, caller: Caller) -> Response:
        try:
            rows = await _holder().gate.delegation_list(caller.subject)
        except PermissionError:
            raise ApiError(503, "ASSIST-DELEGATION-UNAVAILABLE") from None
        return JSONResponse(rows, headers=NO_STORE)

    @operation("delegations_revoke", status=204)
    async def delegations_revoke(request: Request, caller: Caller) -> Response:
        holder = _holder()
        did, purpose = request.path_params["delegation_id"], request.path_params["purpose"]
        if purpose not in DELEGATION_PURPOSES or not DELEGATION_ID.fullmatch(did):
            raise ApiError(422, "ASSIST-API-INVALID")
        try:
            found = await holder.gate.delegation_revoke(caller.subject, did, purpose)
        except PermissionError:
            raise ApiError(503, "ASSIST-DELEGATION-UNAVAILABLE") from None
        if not found:
            raise ApiError(404, "ASSIST-API-NOT-FOUND")
        holder.record("delegation_revoked", caller.subject, did, request.state.correlation_id)
        return Response(status_code=204)

    if signin is not None:
        app.state.signin = signin
        register_signin(app, signin, state.audit)

    # The module's own page script and stylesheet; the frame's assets come from
    # the kit (`/_kit`, app.routers.ui_kit). Behind the sign-in like every other
    # path (SE-56).
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
    ui_kit.register(app, state)
    ui_chat.register(app, state)
    ui_rooms.register(app, state)
    api_flow_notice.register(app, state)
    api_studio_notice.register(app, state)
    api_due.register(app, state)
    channel_erasure.register(app, state)
    api_channel_test.register(app, state)
    ui_settings.register(app, state)
    ui_transparency.register(app, state)
    ui_connections.register(app, state)
    ui_workflows.register(app, state)
    ui_tools.register(app, state)
    ui_delegation.register(app, state)
    me_v2.register(app, state)

    spec = get_openapi(title=app.title, version=app.version, routes=app.routes)

    async def openapi(request: Request) -> Response:
        request.scope["route_name"] = "openapi"
        return JSONResponse(spec)

    app.add_api_route("/api/v1/openapi.json", openapi, methods=["GET"], include_in_schema=False)
    return app
