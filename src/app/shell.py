"""The kit's frame around every page of the assistant (ASS-44, PLT-24, PLT-25; ADR 0045).

The module renders no frame of its own: each page is the content of `main`
inside the kit's `shell` macro, with the input checked by
`papaia_kit.ui.parse_shell_input()` (schema, own links only, catalog reader).
Module names, symbols and the switcher come from the platform catalog the core
renders (`ASSIST_PLATFORM_CATALOG`), the fixed texts and the stylesheet from
the kit; the display name of the module comes from the glossary (E-14).

The frame is display only. A module left out of the switcher, or a row left out
of the navigation, grants or withholds nothing: every route checks the
person's roles on every request.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from papaia_kit.catalog import Catalog, ServicesReader
from papaia_kit.ui import ShellInput, ShellInputError, parse_shell_input, shell_context
from papaia_kit.ui.address import target_url
from papaia_kit.ui.glossary import load_glossary
from papaia_kit.ui.shell import INPUT_FORMAT

from app import __version__

log = logging.getLogger(__name__)

# The id and symbol of the module in the platform catalog; the glossary names it
# "assist" (fixed.modules).
SURFACE_ID = "assistant"
GLOSSARY_ID = "assist"
THEMES = ("light", "dark")
SIDEBARS = ("pinned", "collapsed")
LANGUAGE_SETTINGS = ("browser", "de", "en")
LANG_COOKIE = "pk_lang"
THEME_COOKIE = "pk_appearance"
SIDEBAR_COOKIE = "pk_sidebar"
ADMIN = "assist-admin"
MAX_LABEL = 200
MAX_ROLES = 256
MAX_ROLE = 128
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
# What the shell takes as a form token (input schema `csrf_token`).
CSRF_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{16,512}")

# Page titles and navigation labels (English source text, translated by the
# catalogue). The export of the texts gives them their kind (scripts/export_texts.py).
TITLES: Mapping[str, str] = {
    "chat": "Conversation",
    "rooms": "Rooms",
    "abilities": "Abilities",
    "connections": "Linked accounts",
    "settings": "Settings",
    "transparency": "Standing grants",
    "workflows": "Workflows",
    "toolservers": "Integrations",
    "help": "Help",
    "delegation": "Delegation for Assistant",
}
# The module's own group carries the glossary's name of the module (own_module()).
NAV_LABELS: Mapping[str, str] = {
    "admin": "Administration",
    "me": "My area",
}
# Own pages of the navigation, in order: (key, address).
OWN_ROWS = (
    ("chat", "/chat"),
    ("rooms", "/rooms"),
    ("abilities", "/abilities"),
    ("connections", "/connections"),
    ("settings", "/settings"),
    ("transparency", "/transparency"),
)
# The row of the conversation with the number of unread deliveries (ASS-42-A1).
UNREAD = "{label} ({n} unread)"
# The symbol of the kit sprite each row starts with (shell.md, navigation symbols).
ROW_SYMBOLS: Mapping[str, str] = {
    "chat": "chat",
    "rooms": "messages-square",
    "abilities": "sparkles",
    "connections": "plug",
    "settings": "settings",
    "transparency": "eye",
    "workflows": "flow",
    "toolservers": "server",
    "memory": "sticky-note",
    "reminders": "bell",
}
# Rows into My area (interface spec 2.5): (label, target of the catalog).
ME_ROWS = (("Memory", "memory"), ("Reminders", "reminders"))
ME_LABELS = tuple(label for label, _ in ME_ROWS)


@dataclass(frozen=True)
class Branding:
    """Name and suffix of the brand when the catalog brings no branding (Ä-30)."""

    name: str = "papaia"
    suffix: str = "by Fidonis"


MAX_BRAND = 60


def _clean(value: str, limit: int) -> str:
    return _CONTROL.sub("", value).strip()[:limit].strip()


def branding_from_env(env: Mapping[str, str]) -> Branding:
    """`ASSIST_BRAND_NAME`, `ASSIST_BRAND_TAGLINE`.

    Unset keeps the default; an empty tagline drops the suffix.
    """
    d = Branding()
    name = _clean(env.get("ASSIST_BRAND_NAME", ""), MAX_BRAND) or d.name
    suffix = env.get("ASSIST_BRAND_TAGLINE")
    return Branding(name=name, suffix=d.suffix if suffix is None else _clean(suffix, MAX_BRAND))


class PlatformCatalog:
    """The platform catalog (`platform/services.json`), read by the kit's reader.

    The reader checks schema and content hashes and keeps the last valid state;
    a catalog that cannot be read gives no catalog, never a half one.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.reader = ServicesReader(path)

    @property
    def logo_path(self) -> Path:
        """The installation's logo next to the catalog (`platform/brand-logo`)."""
        return self.path.parent / "brand-logo"

    def get(self) -> Catalog | None:
        try:
            return self.reader.get()
        except Exception:  # noqa: BLE001 - a broken catalog must not break the pages
            log.warning("platform catalog not readable")
            return None


def own_module() -> dict[str, Any]:
    """The module as the frame names it; the display name is the glossary's (E-14)."""
    titles = load_glossary().fixed.modules[GLOSSARY_ID]
    return {
        "id": SURFACE_ID,
        "title": {"de": titles["de"], "en": titles["en"]},
        "icon": SURFACE_ID,
        # The module's release, the second part of the frame's version line.
        "version": __version__,
    }


def label(text: object, fallback: str) -> str:
    """A text of the frame: one line, at most 200 characters, never empty."""
    cleaned = _CONTROL.sub(" ", str(text or "")).strip()[:MAX_LABEL].strip()
    return cleaned or fallback


def roles_for_display(roles: Sequence[str]) -> list[str]:
    """Short plain role names for the switcher; the list grants nothing."""
    out: list[str] = []
    for role in sorted(roles):
        if 0 < len(role) <= MAX_ROLE and not _CONTROL.search(role) and role not in out:
            out.append(role)
    return out[:MAX_ROLES]


def plain(value: Any) -> Any:
    """A catalog read by the kit (read-only mappings, tuples) as plain JSON data."""
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    return value


def navigation(
    catalog: Catalog | None,
    *,
    tr: Callable[[str], str],
    lang: str,
    current: str,
    roles: frozenset[str],
    admin_rows: Sequence[tuple[str, str]],
    from_value: str = "assistant:home:-",
    unread: int = 0,
    linked_accounts: bool = True,
) -> dict[str, Any]:
    """The navigation after the fixed first row "Übersicht" (F-ASS-04).

    Rows into My area appear only when the catalog resolves their target; the
    administration's rows only for `assist-admin`, and only those the caller
    names (pages that exist in this installation). The row of the conversation
    carries the number of unread deliveries in its label (ASS-42-A1): the
    frame's rows have no badge of their own, and the number is read with it.
    The row "Linked accounts" appears only when the installation has the
    platform's connection registry (`linked_accounts`, ADR 0020).
    """
    own = []
    for key, path in OWN_ROWS:
        if key == "connections" and not linked_accounts:
            continue
        row = tr(TITLES[key])
        if key == "chat" and unread > 0:
            row = tr(UNREAD).format(label=row, n=unread)
        own.append({"label": row, "href": path, "symbol": ROW_SYMBOLS[key]})
    groups: list[dict[str, Any]] = [{"label": own_module()["title"][lang], "items": own}]
    if catalog is not None:
        me_rows = []
        for text, target in ME_ROWS:
            href = target_url(catalog, "me", target, from_value=from_value)
            if href is not None:
                me_rows.append(
                    {"label": tr(text), "href": href, "module": "me", "symbol": ROW_SYMBOLS[target]}
                )
        if me_rows:
            groups.append({"label": tr(NAV_LABELS["me"]), "items": me_rows})
    if ADMIN in roles and admin_rows:
        groups.append(
            {
                "label": tr(NAV_LABELS["admin"]),
                "items": [
                    {"label": tr(TITLES[key]), "href": href, "symbol": ROW_SYMBOLS[key]}
                    for key, href in admin_rows
                ],
            }
        )
    return {"current": current, "groups": groups}


def document(
    *,
    catalog: Catalog | None,
    branding: Branding,
    person: str,
    roles: Sequence[str],
    lang: str,
    language_setting: str,
    theme: str,
    sidebar: str,
    csrf: str,
    title: str,
    nav: Mapping[str, Any],
) -> dict[str, Any]:
    """A `papaia.shell-input/1` document for one page."""
    doc: dict[str, Any] = {
        "format": INPUT_FORMAT,
        "module": own_module(),
        "catalog": plain(catalog.data) if catalog is not None else None,
        "person": {"display_name": label(person, "-"), "roles": roles_for_display(roles)},
        "locale": lang,
        "language_setting": language_setting
        if language_setting in LANGUAGE_SETTINGS
        else "browser",
        "theme": theme if theme in THEMES else "system",
        "sidebar": sidebar if sidebar in SIDEBARS else "pinned",
        # A cookie that is no form token gets one that matches nothing: the
        # frame's forms are then refused, as every form with a wrong token.
        "csrf_token": csrf if CSRF_TOKEN.fullmatch(csrf) else secrets.token_urlsafe(32),
        "page": {"title": label(title, "-")},
        "nav": dict(nav),
    }
    if catalog is None or catalog.branding is None:
        brand: dict[str, str] = {"name": branding.name}
        if branding.suffix:
            brand["suffix"] = branding.suffix
        doc["branding"] = brand
    return doc


def checked(doc: dict[str, Any], branding: Branding) -> ShellInput:
    """The checked input; a catalog the shell refuses is left out, never half used."""
    try:
        return parse_shell_input(doc)
    except ShellInputError as exc:
        if doc.get("catalog") is None:
            raise
        log.warning("shell input refused with the catalog: %s", "; ".join(exc.problems[:5]))
    nav = dict(doc["nav"])
    nav["groups"] = [
        {**g, "items": [i for i in g["items"] if "module" not in i]} for g in nav["groups"]
    ]
    nav["groups"] = [g for g in nav["groups"] if g["items"]]
    brand: dict[str, str] = {"name": branding.name}
    if branding.suffix:
        brand["suffix"] = branding.suffix
    return parse_shell_input({**doc, "catalog": None, "branding": brand, "nav": nav})


def context(shell_input: ShellInput) -> dict[str, Any]:
    """What the kit's `shell` macro renders."""
    return shell_context(shell_input)
