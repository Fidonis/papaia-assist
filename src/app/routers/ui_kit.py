"""Routes the kit's frame expects of every module (shell contract 2 and 7; ADR 0045).

- `/_kit/<kit version>/<folder>/<file>`: stylesheet, script, symbols and fonts,
  served from the installed kit (no copy in this repository).
- `/_kit/brand/logo`: the installation's logo next to the catalog, only while
  its SHA-256 equals the catalog's `branding.logo_sha256`.
- `POST /_kit/sidebar`, `/_kit/appearance`, `/_kit/language`: the footer and
  account menu forms (`pk_csrf`). Each sets its setting for this browser,
  answers `303` back to the page it came from and writes one `papaia.audit/1`
  row that names the setting, never the value.
- `POST /auth/logout`: the account menu's sign-out; it continues at `/signout`.
- `/` (overview) and `/help`. The overview hands the receipt of a granted
  delegation on to the conversation, where it is shown.
- `no_access_page`: the kit's state page for a signed-in person without a
  module role (the sign-in answers it in place of a page, status 403).
- `/_kit/specimen`: the kit's specimen page (contract/specimen.md), the kit's
  reference content (`specimen_body`) unchanged inside the module's frame.

Every route but the assets runs behind the sign-in like every page (SE-56).
"""

from __future__ import annotations

import hashlib
import hmac
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import papaia_kit
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from papaia_kit import ui_dist_dir
from papaia_kit.ui.address import target_url
from papaia_kit.ui.messages import no_access_texts
from papaia_kit.ui.specimen import TEXTS as SPECIMEN_TEXTS
from papaia_kit.ui.specimen import specimen_body

from app import shell
from app.api.auth import Caller
from app.api.delegation_flow import RECEIPT, receipt_date
from app.api.state import Installation
from app.i18n.catalog import translate
from app.routers.chrome import chrome, lang_of
from app.routers.ui_settings import ENV

# Folders of the kit's dist directory a page may load, and the file types in each.
ASSETS = {"css": {".css"}, "js": {".js"}, "icons": {".svg"}, "fonts": {".woff2"}}
TYPES = {".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml"}
ONE_YEAR = 365 * 24 * 3600
MAX_FORM_BYTES = 1024
CHOICES = {
    "sidebar": (shell.SIDEBAR_COOKIE, shell.SIDEBARS),
    "appearance": (shell.THEME_COOKIE, shell.THEMES),
    "language": (shell.LANG_COOKIE, shell.LANGUAGE_SETTINGS),
}
ASSET_PREFIX = "/_kit/"
MAX_LOGO_BYTES = 512 * 1024
# Rooms the overview lists under the recent conversations; the rest are on /rooms.
RECENT_ROOMS = 5


def logo_type(data: bytes) -> str | None:
    """PNG or SVG by their first bytes; anything else is no logo."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:256].lstrip().startswith((b"<svg", b"<?xml")):
        return "image/svg+xml"
    return None


def asset_path(version: str, folder: str, name: str) -> Path | None:
    """A file of the kit's dist directory, only of the installed version and known types."""
    suffixes = ASSETS.get(folder)
    if version != papaia_kit.__version__ or suffixes is None:
        return None
    if "/" in name or "\\" in name or name.startswith(".") or Path(name).suffix not in suffixes:
        return None
    path = ui_dist_dir() / folder / name
    return path if path.is_file() else None


def no_access_page(request: Request, state: Installation, reference: str) -> HTMLResponse:
    """The kit's state page "no access" for a signed-in person without a module role.

    The person is known to the identity provider but holds no role of the
    assistant, so the frame shows no name and no row beyond the overview; the
    page names the module, the next step and the reference (correlation id).
    Nothing of the request is echoed.
    """
    lang = lang_of(request)
    module = shell.own_module()["title"][lang]
    title = no_access_texts(lang, module=module, contact=None)[0]
    nobody = Caller(subject="", roles=frozenset())
    values = chrome(request, state, "no_access", title=title, caller=nobody)
    html = ENV.get_template("no_access.html").render(
        **values, reference=reference, module=module, _=lambda t: translate(t, lang)
    )
    return HTMLResponse(html, status_code=403, headers={"Cache-Control": "no-store"})


def back_to(request: Request) -> str:
    """The page the form was sent from, if it is a page of this module; else the overview."""
    referer = urlsplit(request.headers.get("referer") or "")
    own = request.headers.get("host", "")
    if referer.netloc != own or not referer.path.startswith("/") or referer.path.startswith("//"):
        return "/"
    if referer.path.startswith(("/_kit/", "/auth/")):
        return "/"
    return referer.path + (f"?{referer.query}" if referer.query else "")


def _form_ok(request: Request, form: dict[str, Any], kind: str) -> str | None:
    """The chosen value when the form is exactly `pk_csrf` and one known choice."""
    cookie = request.cookies.get("assist_csrf", "")
    sent = form.get("pk_csrf")
    if not shell.CSRF_TOKEN.fullmatch(cookie) or not isinstance(sent, str):
        return None
    if not hmac.compare_digest(cookie, sent):
        return None
    if set(form) != {"pk_csrf", kind}:
        return None
    value = form[kind]
    _, allowed = CHOICES[kind]
    return value if isinstance(value, str) and value in allowed else None


def register(app: FastAPI, state: Installation) -> None:
    async def kit_asset(version: str, folder: str, name: str) -> Response:
        path = asset_path(version, folder, name)
        if path is None:
            return Response(status_code=404)
        media = TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "font/woff2"
        # The path names the kit version: the bytes never change under it.
        return Response(
            path.read_bytes(),
            media_type=media,
            headers={"Cache-Control": f"public, max-age={ONE_YEAR}, immutable"},
        )

    async def brand_logo(request: Request) -> Response:
        request.scope["route_name"] = "frame_logo"
        catalog = state.platform.get() if state.platform is not None else None
        branding = catalog.branding if catalog is not None else None
        digest = str((branding or {}).get("logo_sha256") or "").removeprefix("sha256:")
        if not digest or state.platform is None:
            return Response(status_code=404)
        try:
            with state.platform.logo_path.open("rb") as handle:
                data = handle.read(MAX_LOGO_BYTES + 1)
        except OSError:
            return Response(status_code=404)
        media = logo_type(data)
        if len(data) > MAX_LOGO_BYTES or media is None:
            return Response(status_code=404)
        if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
            return Response(status_code=404)
        # Shown, never run: a script inside an SVG does not execute.
        return Response(
            data,
            media_type=media,
            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"},
        )

    def choice(kind: str) -> Any:
        async def handler(request: Request) -> Response:
            request.scope["route_name"] = f"frame_{kind}"
            if int(request.headers.get("content-length") or 0) > MAX_FORM_BYTES:
                return Response(status_code=413)
            raw = await request.form()
            if len(raw.getlist(kind)) > 1:
                return Response(status_code=400)
            form = {k: v for k, v in raw.items()}
            value = _form_ok(request, form, kind)
            if value is None:
                return Response(status_code=403 if "pk_csrf" not in form else 400)
            cookie, _ = CHOICES[kind]
            response = RedirectResponse(back_to(request), 303)
            if kind == "language" and value == "browser":
                response.delete_cookie(cookie, path="/")
            else:
                response.set_cookie(
                    cookie,
                    value,
                    max_age=ONE_YEAR,
                    path="/",
                    httponly=True,
                    samesite="lax",
                    secure=request.url.scheme == "https",
                )
            state.audit.frame_setting(
                sub=request.state.caller.subject,
                correlation_id=request.state.correlation_id,
                setting=kind,
            )
            return response

        return handler

    app.add_api_route("/_kit/brand/logo", brand_logo, methods=["GET"], include_in_schema=False)
    app.add_api_route(
        ASSET_PREFIX + "{version}/{folder}/{name}",
        kit_asset,
        methods=["GET"],
        include_in_schema=False,
    )
    for kind in CHOICES:
        app.add_api_route(f"/_kit/{kind}", choice(kind), methods=["POST"], include_in_schema=False)
    _register_pages(app, state)


def _register_pages(app: FastAPI, state: Installation) -> None:
    """Sign-out of the account menu, the overview and the help page."""

    async def logout(request: Request) -> Response:
        request.scope["route_name"] = "frame_logout"
        form = dict(await request.form())
        cookie = request.cookies.get("assist_csrf", "")
        sent = form.get("pk_csrf")
        ok = shell.CSRF_TOKEN.fullmatch(cookie) and isinstance(sent, str)
        if not ok or not hmac.compare_digest(cookie, str(sent)):
            return Response(status_code=403)
        return RedirectResponse("/signout", 303)

    def page(template: str, active: str, **values: Any) -> Any:
        async def handler(request: Request) -> Response:
            request.scope["route_name"] = f"page_{active}"
            until = request.query_params.get(RECEIPT, "")
            if active == "home" and receipt_date(until):
                # The receipt of a grant comes along; nothing else is passed on.
                return RedirectResponse(f"/chat?{urlencode({RECEIPT: until})}", 303)
            lang = lang_of(request)

            def tr(text: str) -> str:
                return translate(text, lang)

            extra = await _extra(request, active, tr)
            html = ENV.get_template(template).render(
                **chrome(request, state, active), _=tr, **values, **extra
            )
            return HTMLResponse(html)

        return handler

    async def _extra(request: Request, active: str, tr: Any) -> dict[str, Any]:
        if active != "home":
            return {}
        person = request.state.caller.subject
        # The recent conversations: the person's own and the rooms the person is in.
        rooms = await state.rooms.rooms_of(person) if state.rooms is not None else []
        talked = bool(await state.chat.lines(person))
        catalog = state.platform.get() if state.platform is not None else None
        links = []
        if catalog is not None:
            for text, target in (
                ("Memory (in My area)", "memory"),
                ("Reminders (in My area)", "reminders"),
            ):
                href = target_url(catalog, "me", target, from_value="assistant:home:-")
                if href is not None:
                    links.append((href, tr(text)))
        return {
            "me_links": links,
            "rooms": rooms[:RECENT_ROOMS],
            "talked": talked,
            # Mail and calendar reach the person only through the registry (ADR 0020).
            "mail": state.connections is not None,
        }

    async def specimen(request: Request) -> Response:
        request.scope["route_name"] = "page_specimen"
        lang = lang_of(request)
        values = chrome(request, state, "specimen", title=SPECIMEN_TEXTS[lang]["title"])
        html = ENV.get_template("specimen.html").render(**values, body=specimen_body(lang))
        return HTMLResponse(html)

    app.add_api_route("/auth/logout", logout, methods=["POST"], include_in_schema=False)
    app.add_api_route("/_kit/specimen", specimen, methods=["GET"], include_in_schema=False)
    app.add_api_route("/", page("home.html", "home"), methods=["GET"], include_in_schema=False)
    app.add_api_route("/help", page("help.html", "help"), methods=["GET"], include_in_schema=False)
