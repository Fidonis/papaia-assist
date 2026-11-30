"""What every page shows around its content: the kit's frame (ASS-44, PLT-25; ADR 0045).

`chrome()` builds the shell input of one page (catalog, person, language,
appearance, navigation) and hands the templates the context of the kit's
`shell` macro as `pk`. The list of the other modules comes only from the
platform catalog; without a catalog the frame shows the own module alone.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from fastapi import Request

from app import shell
from app.api.auth import Caller
from app.api.state import Installation
from app.i18n.catalog import translate

_LANG = re.compile(r"^\s*([a-zA-Z]{2})")
# The administration's role; the pages check it on every request.
ADMIN = shell.ADMIN


def lang_of(request: Request) -> str:
    """The person's language: the setting of the account menu, else the browser's."""
    chosen = request.cookies.get(shell.LANG_COOKIE, "")
    if chosen in ("de", "en"):
        return chosen
    match = _LANG.match(request.headers.get("Accept-Language", ""))
    return "de" if match and match.group(1).lower() == "de" else "en"


def current_path(path: str) -> str:
    """The page's own path as the frame's `nav/current`: percent-encoded, never `//`.

    The path comes from the request as sent; characters outside the shell
    input's grammar are encoded, and a path that would read as another host
    counts as the overview.
    """
    encoded = quote(path, safe="/._~!$&'()*+,;=:@-%")
    return encoded if encoded.startswith("/") and not encoded.startswith("//") else "/"


def admin_rows(state: Installation) -> tuple[tuple[str, str], ...]:
    """The administration's pages exist only with what they release."""
    return (
        *((("workflows", "/workflows"),) if state.workflow_gate is not None else ()),
        *((("toolservers", "/toolservers"),) if state.tool_gate is not None else ()),
    )


def chrome(
    request: Request,
    state: Installation,
    active: str,
    *,
    under: str | None = None,
    title: str | None = None,
    caller: Caller | None = None,
) -> dict[str, Any]:
    """Context of a page: `pk`, what the kit's `shell` macro renders, and
    `pk_lang`/`pk_csrf`, what the kit's component macros read (pk/components.html).

    `under` names the row a page below it marks as current (a room under "Rooms");
    `title` is a page title that is already in the page's language (the kit's
    specimen page), else the title comes from `shell.TITLES`. `caller` stands in
    for the signed-in person where the request has none (the state page of a
    person without a module role).
    """
    lang = lang_of(request)

    def tr(text: str) -> str:
        return translate(text, lang)

    bare = caller is not None
    if caller is None:
        caller = request.state.caller
    catalog = state.platform.get() if state.platform is not None else None
    branding = state.branding if isinstance(state.branding, shell.Branding) else shell.Branding()
    if title is None:
        title = tr(shell.TITLES[active]) if active in shell.TITLES else tr("Overview")
    nav = (
        # Without a module role no row beyond the frame's overview leads anywhere.
        {"current": "/", "groups": []}
        if bare
        else shell.navigation(
            catalog,
            tr=tr,
            lang=lang,
            current=under or current_path(request.url.path),
            roles=caller.roles,
            admin_rows=admin_rows(state),
            # Counted for the signed-in person before the page (app.api.app).
            unread=getattr(request.state, "unread", 0),
            linked_accounts=linked_accounts(state, caller.subject),
        )
    )
    doc = shell.document(
        catalog=catalog,
        branding=branding,
        person=caller.name or caller.subject,
        roles=sorted(caller.roles),
        lang=lang,
        language_setting=request.cookies.get(shell.LANG_COOKIE, "browser"),
        theme=request.cookies.get(shell.THEME_COOKIE, "system"),
        sidebar=request.cookies.get(shell.SIDEBAR_COOKIE, "pinned"),
        csrf=request.cookies.get("assist_csrf", ""),
        title=title,
        nav=nav,
    )
    return {
        "pk": shell.context(shell.checked(doc, branding)),
        "pk_lang": lang,
        # The frame's own token: the same as the page's forms send as `csrf`.
        "pk_csrf": doc["csrf_token"],
    }


def linked_accounts(state: Installation, person: str) -> bool:
    """Whether the navigation leads to the page "Linked accounts" (ADR 0020).

    With the registry always; without it only while the identity provider waits
    for an approval of this person (CIBA, SE-03), which only that page confirms.
    """
    if state.connections is not None:
        return True
    return state.approvals is not None and bool(state.approvals.pending_of(person))
