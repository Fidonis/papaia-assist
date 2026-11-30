"""Delivered pages load nothing from another host (ASS-38-A3, OP-02).

Every page of ui/pages.yaml is served the way the design check serves it, with
a signed-in person (tests/design_serve.py), and so are the state page "no
access" and the files the pages load. The page source names every script,
stylesheet, font, image and icon by a path of the module's own origin, and
every page answers with a content security policy that lets the browser load
from that origin only: a reference to a foreign host that slipped into a
template, a catalog or a stylesheet is refused by the browser as well.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import design_serve
import pytest
import yaml

from app.api.app import create_app
from app.api.auth import AuthError, Caller
from app.api.state import Installation

from .asgi import Client

ROOT = Path(__file__).resolve().parents[2]
PAGES = [
    row["path"]
    for row in yaml.safe_load((ROOT / "ui" / "pages.yaml").read_text(encoding="utf-8"))["pages"]
    if "path" in row
]
# Attributes through which a browser loads something on its own, per element.
# `<a href>` and `<form action>` are navigation, not a resource of the page.
LOADS = {
    "script": ("src",),
    "img": ("src", "srcset"),
    "source": ("src", "srcset"),
    "use": ("href", "xlink:href"),
    "image": ("href", "xlink:href"),
    "iframe": ("src",),
    "frame": ("src",),
    "embed": ("src",),
    "object": ("data",),
    "video": ("src", "poster"),
    "audio": ("src",),
    "track": ("src",),
    "input": ("src",),
}
# `<link>` loads for these relations; others (alternate, canonical) only name an address.
LINK_LOADS = {"stylesheet", "icon", "preload", "modulepreload", "prefetch", "manifest"}
FOREIGN = re.compile(r"^\s*(?:[a-z][a-z0-9+.-]*:|//|\\\\)", re.I)
CSS_URL = re.compile(r"""url\(\s*['"]?([^'")\s]+)|@import\s+['"]([^'"]+)""", re.I)
# The only sources a directive of the policy may name: the own origin, nothing,
# and inline images for the kit's icons (no host).
OWN = {"'self'", "'none'", "data:"}


class _Refs(HTMLParser):
    """Every address the page makes the browser load, and every inline style."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.loads: list[str] = []
        self.styles: list[str] = []
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: v or "" for k, v in attrs}
        names = LOADS.get(tag, ())
        if tag == "link" and set(values.get("rel", "").lower().split()) & LINK_LOADS:
            names = ("href", "imagesrcset")
        for name in names:
            value = values.get(name)
            if value is None:
                continue
            parts = value.split(",") if name.endswith("srcset") else [value]
            self.loads += [p.strip().split(" ")[0] for p in parts if p.strip()]
        if "style" in values:
            self.styles.append(values["style"])
        self._in_style = tag == "style"

    def handle_endtag(self, tag: str) -> None:
        self._in_style = False if tag == "style" else self._in_style

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.styles.append(data)


def refs(html: str) -> _Refs:
    parser = _Refs()
    parser.feed(html)
    return parser


def css_refs(text: str) -> list[str]:
    return [a or b for a, b in CSS_URL.findall(text)]


def policy(header: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for part in header.split(";"):
        words = part.split()
        if words:
            out[words[0].lower()] = words[1:]
    return out


@dataclass(frozen=True)
class Site:
    client: Client
    headers: dict[str, str]
    pages: dict[str, str]

    def get(self, path: str) -> Any:
        return self.client.get(path, headers=self.headers)


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Site]:
    s = design_serve.build(tmp_path_factory.mktemp("local"), 56998)
    pages = asyncio.run(design_serve.seed(s))
    cookie = "; ".join(f"{k}={v}" for k, v in design_serve.cookies(s).items())
    yield Site(Client(s.app), {"Cookie": cookie, "Accept-Language": "de"}, pages)


def _assert_own_policy(response: Any, where: str) -> None:
    header = response.headers.get("content-security-policy")
    assert header, f"{where}: no content security policy"
    directives = policy(header)
    assert directives.get("default-src") == ["'self'"], (where, header)
    assert directives.get("object-src") == ["'none'"], (where, header)
    assert directives.get("base-uri") == ["'self'"], (where, header)
    for name, sources in directives.items():
        assert set(sources) <= OWN, (where, name, sources)


@pytest.mark.req("OP-02")
@pytest.mark.parametrize("path", PAGES)
def test_every_page_loads_only_from_its_own_origin(site: Site, path: str) -> None:
    r = site.get(site.pages[path])
    assert r.status_code == 200, r.text[:300]
    found = refs(r.text)
    assert found.loads, path  # the page loads the kit's stylesheet at least
    assert [u for u in found.loads if FOREIGN.match(u)] == [], path
    assert [u for s in found.styles for u in css_refs(s) if FOREIGN.match(u)] == [], path


@pytest.mark.req("OP-02")
@pytest.mark.parametrize("path", PAGES)
def test_every_page_tells_the_browser_to_load_from_its_own_origin_only(
    site: Site, path: str
) -> None:
    _assert_own_policy(site.get(site.pages[path]), path)


@pytest.mark.req("OP-02")
def test_the_files_the_pages_load_name_no_other_host(site: Site) -> None:
    seen: set[str] = set()
    for path in PAGES:
        seen |= {u.split("#")[0] for u in refs(site.get(site.pages[path]).text).loads}
    sheets = {u for u in seen if u.split("?")[0].endswith(".css")}
    scripts = {u for u in seen if u.split("?")[0].endswith(".js")}
    assert sheets and scripts
    for url in sorted(sheets):
        r = site.get(url)
        assert r.status_code == 200, url
        # Fonts and images of a stylesheet come from beside it, never from a font service.
        assert [
            u for u in css_refs(r.text) if FOREIGN.match(u) and not u.startswith("data:")
        ] == [], url
    for url in sorted(scripts):
        r = site.get(url)
        assert r.status_code == 200, url
        # A script reaches only its own origin: no absolute address in its source.
        assert re.findall(r"""['"`](?:https?:)?//[^'"`\s]+""", r.text) == [], url


@pytest.mark.req("OP-02")
class _NoRole:
    """A valid sign-in without a role of the module, as the realm answers it."""

    def verify(
        self, token: str, *, effect: str = "read", correlation_id: str | None = None
    ) -> Caller:
        del token, effect, correlation_id
        raise AuthError("no module role", status=403)


@pytest.mark.req("OP-02")
def test_the_state_page_no_access_carries_the_same_policy() -> None:
    c = Client(create_app(Installation(), _NoRole()))
    r = c.get("/chat", headers={"Authorization": "Bearer t-otto", "Accept-Language": "de"})
    assert r.status_code == 403  # noqa: PLR2004
    assert r.headers["content-type"].startswith("text/html")
    _assert_own_policy(r, "no access")
    found = refs(r.text)
    assert found.loads
    assert [u for u in found.loads if FOREIGN.match(u)] == []
