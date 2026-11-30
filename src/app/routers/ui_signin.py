"""Routes of the page sign-in (AR-18, SE-56); the flow itself is in app.api.signin."""

from __future__ import annotations

from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.api.sessions import SessionError
from app.api.signin import (
    BACKCHANNEL_PATH,
    FLOW_COOKIE,
    FLOW_MAX_AGE,
    SESSION_COOKIE,
    SignInError,
    WebSignIn,
)
from app.auth.audit import AuditLog
from app.auth.realm import LogoutError
from app.errors import message
from app.tracing import HEADER, correlation_id

# A logout token is a signed JWT of a few kilobytes; the form holds nothing else.
LOGOUT_BODY_MAX = 16 * 1024


def _lang(request: Request) -> str:
    accept = request.headers.get("Accept-Language", "")
    return "de" if accept.lower().startswith("de") else "en"


def _cid(request: Request) -> str:
    """The request's correlation id as the middleware set it (also on its response)."""
    cid = getattr(request.state, "correlation_id", None)
    return cid if isinstance(cid, str) else correlation_id(request.headers.get(HEADER))


def set_session_cookie(response: Response, signin: WebSignIn, session_id: str, life: int) -> None:
    """The opaque id of the session; never a token (ADR 0061)."""
    response.set_cookie(
        SESSION_COOKIE,
        session_id,
        max_age=life,
        path="/",
        httponly=True,
        samesite="lax",
        secure=signin.secure,
    )


def register(app: FastAPI, signin: WebSignIn, audit: AuditLog) -> None:  # noqa: C901
    async def start(request: Request) -> Response:
        request.scope["route_name"] = "signin"
        url, flow = signin.start(
            request.query_params.get("next"), fresh=request.query_params.get("fresh") == "1"
        )
        r = RedirectResponse(url, 303)
        r.set_cookie(
            FLOW_COOKIE,
            flow,
            max_age=FLOW_MAX_AGE,
            path="/signin",
            httponly=True,
            samesite="lax",
            secure=signin.secure,
        )
        return r

    async def callback(request: Request) -> Response:
        request.scope["route_name"] = "signin_callback"
        cid = _cid(request)
        try:
            tokens, target = await signin.finish(
                request.cookies.get(FLOW_COOKIE),
                request.query_params.get("state", ""),
                request.query_params.get("code", ""),
            )
            # A new id on every sign-in; the browser's session before it ends.
            session_id, life = await signin.sessions.start(
                tokens,
                audit=audit,
                correlation_id=cid,
                previous=request.cookies.get(SESSION_COOKIE),
            )
        except (SignInError, SessionError, ValueError, KeyError):
            code = "ASSIST-SIGNIN-FAILED"
            r: Response = JSONResponse(
                {"code": code, "message": message(code, _lang(request))}, 400
            )
            r.delete_cookie(FLOW_COOKIE, path="/signin")
            return r
        r = RedirectResponse(target, 303)
        r.delete_cookie(FLOW_COOKIE, path="/signin")
        set_session_cookie(r, signin, session_id, life)
        return r

    async def signout(request: Request) -> Response:
        request.scope["route_name"] = "signout"
        id_token = await signin.sessions.end(
            request.cookies.get(SESSION_COOKIE, ""),
            audit=audit,
            correlation_id=_cid(request),
        )
        r = RedirectResponse(signin.signout_url(id_token), 303)
        r.delete_cookie(SESSION_COOKIE, path="/")
        return r

    async def backchannel(request: Request) -> Response:
        """OpenID Connect Back-Channel Logout 1.0: the provider ends a session (PLT-29)."""
        request.scope["route_name"] = "signin_backchannel"
        handler = signin.backchannel
        no_store = {"Cache-Control": "no-store"}
        refused = JSONResponse({"error": "invalid_request"}, 400, headers=no_store)
        if handler is None:
            return JSONResponse({"error": "invalid_request"}, 404, headers=no_store)
        kind = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        body = await request.body()
        if kind != "application/x-www-form-urlencoded" or len(body) > LOGOUT_BODY_MAX:
            return refused
        try:
            fields = parse_qs(body.decode("ascii"), strict_parsing=True)
        except (UnicodeDecodeError, ValueError):
            return refused
        tokens = fields.get("logout_token", [])
        if set(fields) != {"logout_token"} or len(tokens) != 1:
            return refused
        try:
            sub, sid = handler.handle(tokens[0], correlation_id=request.headers.get(HEADER))
        except LogoutError:
            return refused
        # The rows of the ended session go with it; the row above names the operation.
        await signin.sessions.end_provider_session(sub=sub, sid=sid)
        return Response(status_code=200, headers=no_store)

    app.add_api_route("/signin", start, methods=["GET"], include_in_schema=False)
    app.add_api_route(BACKCHANNEL_PATH, backchannel, methods=["POST"], include_in_schema=False)
    app.add_api_route("/signin/callback", callback, methods=["GET"], include_in_schema=False)
    app.add_api_route("/signout", signout, methods=["GET"], include_in_schema=False)
