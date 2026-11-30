"""German and English texts; static WCAG 2.1 AA checks of the web pages (NF-11, SOLL).

English is the source text; the German catalogue must translate every text of
the pages and every error text. The page checks are static (markup rules a
template can be held to); a check with assistive technology is due before 1.0.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.errors import CATALOG

ROOT = Path(__file__).resolve().parents[2] / "src" / "app"
TEMPLATES = sorted((ROOT / "templates").rglob("*.html"))


def _german() -> dict[str, str]:
    po = (ROOT / "locale" / "de" / "LC_MESSAGES" / "messages.po").read_text(encoding="utf-8")
    pairs = re.findall(r'msgid "((?:[^"\\]|\\.)*)"\nmsgstr "((?:[^"\\]|\\.)*)"', po)
    return {k.replace('\\"', '"'): v for k, v in pairs if k}


@pytest.mark.req("NF-11")
def test_every_page_text_and_error_text_has_a_german_translation() -> None:
    de = _german()
    texts = {t for f in TEMPLATES for t in re.findall(r'_\("((?:[^"\\]|\\.)*)"\)', f.read_text())}
    texts |= {str(v) for v in CATALOG.values()}
    missing = sorted(t for t in texts if not de.get(t))
    assert missing == []


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.problems: list[str] = []
        self.button_text: list[str] | None = None
        self.radios_outside_fieldset = 0
        self.ids: set[str] = set()
        self.label_for: set[str] = set()
        self.inputs_needing_label: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(str(a["id"]))
        if tag == "label" and a.get("for"):
            self.label_for.add(str(a["for"]))
        if tag == "img" and "alt" not in a:
            self.problems.append("img without alt")
        if tag == "th" and "scope" not in a:
            self.problems.append("th without scope")
        if tag in {"input", "select", "textarea"} and a.get("type") != "hidden":
            if a.get("type") == "radio" and "fieldset" not in self.stack:
                self.radios_outside_fieldset += 1
            if "label" not in self.stack and not a.get("aria-label"):
                self.inputs_needing_label.append(str(a.get("id") or a.get("name")))
        if tag == "button":
            self.button_text = [str(a.get("aria-label") or "")]
        if tag not in {"input", "img", "meta", "link", "br", "hr"}:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "button" and self.button_text is not None:
            if not "".join(self.button_text).strip():
                self.problems.append("button without text")
            self.button_text = None
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass

    def handle_data(self, data: str) -> None:
        if self.button_text is not None:
            self.button_text.append(data)


@pytest.mark.req("NF-11")
@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.name)
@pytest.mark.sector("E-24")
def test_page_markup_meets_the_static_rules(template: Path) -> None:
    page = _Page()
    page.feed(template.read_text(encoding="utf-8"))
    unlabelled = [i for i in page.inputs_needing_label if i not in page.label_for]
    assert (page.problems, page.radios_outside_fieldset, unlabelled) == ([], 0, [])


@pytest.mark.req("NF-11")
def test_the_page_language_follows_the_reader() -> None:
    """The kit's frame sets `lang`; the account menu's choice wins over the browser."""
    from api.asgi import Client  # noqa: PLC0415

    from app.api.app import create_app  # noqa: PLC0415
    from app.api.auth import Caller, StaticVerifier  # noqa: PLC0415
    from app.api.state import Installation  # noqa: PLC0415

    c = Client(create_app(Installation(), StaticVerifier({"t": Caller("anna", frozenset())})))
    cookie = "assist_csrf=" + "c" * 32
    bearer = {"Authorization": "Bearer t"}
    de = c.get("/settings", headers={**bearer, "Cookie": cookie, "Accept-Language": "de-DE"}).text
    assert '<html lang="de"' in de and "Einstellungen" in de
    en = c.get("/settings", headers={**bearer, "Cookie": cookie, "Accept-Language": "en"}).text
    assert '<html lang="en"' in en
    chosen = c.get(
        "/settings",
        headers={**bearer, "Cookie": cookie + "; pk_lang=en", "Accept-Language": "de"},
    ).text
    assert '<html lang="en"' in chosen


@pytest.mark.req("NF-11", "AR-18")
def test_german_texts_address_the_person_formally_as_in_the_manager() -> None:
    informal = re.compile(r"\b(du|dein\w*|dich|dir)\b", re.IGNORECASE)
    hits = [v for v in _german().values() if informal.search(v)]
    assert hits == []
