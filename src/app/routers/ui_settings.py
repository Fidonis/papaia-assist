"""Settings page (FA-77, FA-78, AR-18): server-rendered, same logic as the REST surface.

Only levels within the person's ceiling are offered; forbidden kinds of action
are not shown as choices at all.
"""

from __future__ import annotations

import hmac
import time
import unicodedata
from pathlib import Path
from typing import Any

import papaia_kit
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape
from papaia_kit.ui import extend_environment

from app.api.state import Installation, SettingsError
from app.core.levels import ACTION_TYPES, EffectClass, offered_levels
from app.core.personal_settings import fresh
from app.errors import message
from app.i18n.catalog import translate
from app.routers.chrome import chrome, lang_of

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
# The module's templates first, then the kit's (`pk/shell.html`, `pk/components.html`;
# ADR 0045): `extend_environment` adds the kit loader after the module's and the
# helpers of the kit's macros, whose symbols point at the served sprite.
ENV = Environment(
    loader=FileSystemLoader(TEMPLATES),
    autoescape=select_autoescape(default=True, default_for_string=True),
)
extend_environment(ENV, sprite=f"/_kit/{papaia_kit.__version__}/icons/sprite.svg")
# Hidden characters (control, format, private use, separators) the kit's macros refuse.
HIDDEN = frozenset({"Cc", "Cf", "Co", "Cs", "Zl", "Zp"})
SHOWN_MAX = 2000


def shown(value: object) -> str:
    """A text of a person, a room or a system as a kit macro takes it: one line
    without hidden characters, at most SHOWN_MAX characters, never empty."""
    text = "".join(
        " " if unicodedata.category(ch) in HIDDEN else ch for ch in str(value or "")
    ).strip()
    if len(text) > SHOWN_MAX:
        text = text[: SHOWN_MAX - 1] + "…"
    return text or "–"


ENV.filters["shown"] = shown

ACTION_LABELS = {
    "mail.mark": "Mark mail",
    "mail.move": "Move mail to my folders",
    "mail.draft": "Draft replies in my mailbox",
    "calendar.tentative": "Enter appointments tentatively",
    "task.create": "Create tasks for me",
    "app.draft": "Prepare private app drafts for me",
    "chat.reply": "Reply in my own rooms",
    "wiki.edit": "Edit wiki pages",
    "docs.edit": "Edit shared documents",
    "mail.send_external": "Send mail outside the company",
    "mail.send_internal": "Send mail inside the company",
    "calendar.invite": "Invite others to appointments",
    "workflow.start": "Start workflows in Flow",
}
LEVEL_NAMES = (
    "Off",
    "Propose",
    "Draft",
    "After approval",
    "Do and report",
    "On its own",
)
PROFILES = (("reserved", "Reserved"), ("balanced", "Balanced"), ("proactive", "Proactive"))
LEARNING = (
    ("off", "Off"),
    ("ask", "Ask first: your assistant proposes what to remember"),
    ("silent", "Silent: your assistant notes patterns itself, marked as derived"),
)
GROUP = (
    ("addressed_only", "Only when addressed"),
    ("attentive", "Attentive: may offer help when its topic comes up"),
)


# Entries waiting for a new sign-in are kept as long as a sign-in may take.
PENDING_SECONDS = 600
KEPT = "Your entries are kept. Please check them and save."


def _lang(request: Request) -> str:
    return lang_of(request)


def _csrf_ok(request: Request, form: dict[str, Any]) -> bool:
    cookie = request.cookies.get("assist_csrf", "")
    sent = str(form.get("csrf", ""))
    return bool(cookie) and hmac.compare_digest(cookie, sent)


def _merged(current: dict[str, Any], entries: dict[str, Any]) -> dict[str, Any]:
    levels = {**current["levels"], **entries.get("levels", {})}
    return {**current, **entries, "levels": levels}


def register(app: FastAPI, state: Installation) -> None:  # noqa: C901, PLR0915
    def render(
        request: Request,
        *,
        error: str = "",
        status: int = 200,
        entries: dict[str, Any] | None = None,
        step_up: bool = False,
    ) -> HTMLResponse:
        lang = _lang(request)

        def tr(text: str) -> str:
            return translate(text, lang)

        person = request.state.caller.subject
        notice = ""
        if entries is None:
            entries = _pending(person)
            notice = tr(KEPT) if entries else ""
        settings = _merged(state.settings_for(person), entries or {})
        rows = []
        names = [tr(n) for n in LEVEL_NAMES]
        for name, action in ACTION_TYPES.items():
            if action.effect in (EffectClass.READ, EffectClass.FORBIDDEN):
                continue
            rows.append(
                {
                    "name": name,
                    "label": tr(ACTION_LABELS[name]),
                    "offered": offered_levels(action, state.ceilings, state.limits),
                    "current": settings["levels"].get(name, 0),
                    # The choices of the field pattern's radio group: (level, its name).
                    "choices": [
                        (n, names[n]) for n in offered_levels(action, state.ceilings, state.limits)
                    ],
                }
            )
        # Only the group modes the organisation released are offered (DS-07).
        released = state.offered().get("group_mode", [k for k, _ in GROUP])
        html = ENV.get_template("settings.html").render(
            **chrome(request, state, "settings"),
            _=tr,
            lang=lang,
            csrf=request.cookies.get("assist_csrf", ""),
            version=state.settings_etag(person),
            error=error,
            notice=notice,
            step_up=step_up,
            settings=settings,
            levels=rows,
            level_names=names,
            profiles=[(k, tr(v)) for k, v in PROFILES],
            learning_modes=[(k, tr(v)) for k, v in LEARNING],
            group_modes=[(k, tr(v)) for k, v in GROUP if k in released],
            me_url=state.me_url,
        )
        return HTMLResponse(html, status)

    def _pending(person: str) -> dict[str, Any] | None:
        kept = state.pending_forms.get(person)
        if kept is None:
            return None
        if kept[0] < time.time():
            del state.pending_forms[person]
            return None
        return kept[1]

    def _guard(request: Request, form: dict[str, Any], change: dict[str, Any]) -> Response | None:
        """The answer when the page may not apply the change as it is."""
        lang = _lang(request)
        person = request.state.caller.subject
        sent = form.get("version")
        if sent is not None and str(sent) != state.settings_etag(person):
            # Another window saved first: show what is stored now (ADR 0035).
            code = "ASSIST-SETTINGS-CHANGED-ELSEWHERE"
            return render(request, error=message(code, lang), status=409, entries={})
        if state.widens(person, change) and not fresh(
            request.state.caller.auth_time, now=time.time()
        ):
            # Kept for the person's return from a new sign-in; never applied
            # without a press on "Save" after it.
            state.pending_forms[person] = (time.time() + PENDING_SECONDS, change)
            return render(
                request,
                error=message("ASSIST-SETTINGS-STEP-UP", lang),
                status=403,
                entries=change,
                step_up=True,
            )
        return None

    async def show(request: Request) -> Response:
        request.scope["route_name"] = "page_settings"
        await state.load_settings(request.state.caller.subject)
        return render(request)

    async def change(request: Request) -> Response:
        request.scope["route_name"] = "page_settings_change"
        form = dict(await request.form())
        if not _csrf_ok(request, form):
            return render(
                request, error=message("ASSIST-API-FORBIDDEN", _lang(request)), status=403
            )
        body: dict[str, Any] = {"levels": {}}
        for key, value in form.items():
            if key in ("csrf", "version"):
                continue
            if key.startswith("level:"):
                try:
                    body["levels"][key.removeprefix("level:")] = int(str(value))
                except ValueError:
                    body["levels"][key.removeprefix("level:")] = -1
            else:
                body[key] = str(value)
        person = request.state.caller.subject
        await state.load_settings(person)
        try:
            checked = state.validate_settings(body)
        except SettingsError as exc:
            return render(request, error=message(exc.code, _lang(request)), status=422)
        refused = _guard(request, form, checked)
        if refused is not None:
            return refused
        state.change_settings(person, checked)
        await state.store_settings(person)
        state.pending_forms.pop(person, None)
        return RedirectResponse("/settings", 303)

    async def profile(request: Request) -> Response:
        request.scope["route_name"] = "page_settings_profile"
        form = dict(await request.form())
        if not _csrf_ok(request, form):
            return render(
                request, error=message("ASSIST-API-FORBIDDEN", _lang(request)), status=403
            )
        person = request.state.caller.subject
        await state.load_settings(person)
        name = str(form.get("profile"))
        try:
            chosen = state.profile_settings(name)
        except SettingsError as exc:
            return render(request, error=message(exc.code, _lang(request)), status=422)
        refused = _guard(request, form, chosen)
        if refused is not None:
            return refused
        state.apply_start_profile(person, name)
        await state.store_settings(person)
        state.pending_forms.pop(person, None)
        return RedirectResponse("/settings", 303)

    app.add_api_route("/settings", show, methods=["GET"], include_in_schema=False)
    app.add_api_route("/settings", change, methods=["POST"], include_in_schema=False)
    app.add_api_route("/settings/profile", profile, methods=["POST"], include_in_schema=False)
