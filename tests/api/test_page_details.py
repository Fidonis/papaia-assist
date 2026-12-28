"""Details of the pages that the screenshots showed wrong (PLT-76, AR-18, NF-11).

- Date and time fields of the reminder forms carry the format as a hint tied
  to the field, in the language of the page (the native control alone shows
  the browser's format, for example "mm/dd/yyyy").
- The form card of remembering or a reminder stands below the scrolling lines,
  not inside them: inside, the box scrolled to its end and cut the first
  bubble into a thin empty strip under the intro text.
- The page of the person's accounts has one button that adds an account, and
  the example path of a calendar is a help text, not a loose line.
- The navigation names the person's accounts and the administration's
  integrations with words that cannot be confused.

The pages come from the stand-ins of the design check (tests/design_serve.py).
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

from .asgi import Client

STATIC = Path(__file__).resolve().parents[2] / "src" / "app" / "static"


@dataclass(frozen=True)
class Site:
    client: Client
    served: design_serve.Served
    pages: dict[str, str]

    def get(self, path: str, lang: str = "de") -> Any:
        cookie = f"assist_session={self.served.session}; assist_csrf={self.served.csrf}"
        return self.client.get(path, headers={"Cookie": cookie, "Accept-Language": lang})


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Site]:
    served = design_serve.build(tmp_path_factory.mktemp("page-details"), 56996)
    pages = asyncio.run(design_serve.seed(served))
    yield Site(Client(served.app), served, pages)


def main_of(html: str) -> str:
    return html.split('id="pk-main"', 1)[1].split("</main>", 1)[0]


def nav_of(html: str) -> list[str]:
    """The labels of the frame's own navigation rows (before the content)."""
    frame = html.split('id="pk-main"', 1)[0]
    return [
        label.strip()
        for href, label in re.findall(
            # Every row starts with its symbol (kit 0.4.0), the label follows it.
            r'<a[^>]*href="(/[^"]*)"[^>]*>\s*(?:<svg\b.*?</svg>\s*)?'
            r'<span class="pk-label">([^<]+)</span>',
            frame,
            flags=re.S,
        )
    ]


class _Ancestry(HTMLParser):
    """Records, for every element with one of the wanted attributes, the ids of its ancestors."""

    VOID = frozenset({"input", "br", "img", "meta", "link", "hr", "source", "use", "col", "wbr"})

    def __init__(self, attr: str) -> None:
        super().__init__()
        self.attr = attr
        self.stack: list[tuple[str, str]] = []
        self.found: list[tuple[str, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if self.attr in values:
            self.found.append((str(values[self.attr]), [i for _, i in self.stack if i]))
        if tag not in self.VOID:
            self.stack.append((tag, str(values.get("id") or "")))

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return


def ancestors(html: str, attr: str) -> list[tuple[str, list[str]]]:
    parser = _Ancestry(attr)
    parser.feed(html)
    return parser.found


def field(html: str, ident: str) -> tuple[str, str]:
    """The attributes of the control `ident` and the text of its hint."""
    control = re.search(rf'<input\b[^>]*\bid="{ident}"[^>]*>', html)
    assert control, ident
    hint = re.search(rf'<p id="{ident}-hint">(.*?)</p>', html, re.S)
    assert hint, f"{ident} has no hint"
    return control[0], hint[1]


# -- date and time fields -------------------------------------------------------------------


@pytest.mark.req("NF-11")
@pytest.mark.parametrize(
    ("lang", "date_hint", "time_hint"),
    [
        ("de", "Tag, Monat und Jahr, zum Beispiel 07.03.2026", "24 Stunden, zum Beispiel 14:05"),
        ("en", "Day, month and year, for example 7 Mar 2026", "24 hours, for example 14:05"),
    ],
)
def test_the_reminder_card_says_the_format_of_date_and_time(
    site: Site, lang: str, date_hint: str, time_hint: str
) -> None:
    html = main_of(site.get("/chat?card=reminder", lang).text)
    control, hint = field(html, "as-card-date")
    assert 'type="date"' in control and 'aria-describedby="as-card-date-hint"' in control
    assert hint == date_hint
    control, hint = field(html, "as-card-time")
    assert 'type="time"' in control and 'aria-describedby="as-card-time-hint"' in control
    assert hint == time_hint


@pytest.mark.req("NF-11")
def test_the_room_reminder_form_says_the_format_of_date_and_time(site: Site) -> None:
    html = main_of(site.get(site.pages["/rooms/{room_id}"]).text)
    control, hint = field(html, "as-room-remind-date")
    assert 'type="date"' in control and 'aria-describedby="as-room-remind-date-hint"' in control
    assert hint == "Tag, Monat und Jahr, zum Beispiel 07.03.2026"
    control, hint = field(html, "as-room-remind-time")
    assert 'aria-describedby="as-room-remind-time-hint"' in control
    assert hint == "24 Stunden, zum Beispiel 14:05"


# -- the card below the lines ---------------------------------------------------------------


@pytest.mark.req("AR-18")
@pytest.mark.parametrize("kind", ["memory", "reminder"])
def test_a_form_card_stands_below_the_scrolling_lines_not_inside(site: Site, kind: str) -> None:
    html = main_of(site.get(f"/chat?card={kind}").text)
    [(found, parents)] = ancestors(html, "data-as-card")
    assert found == kind
    assert "lines" not in parents and "as-cards" in parents
    # The lines keep the conversation; the card follows them, before the field.
    assert html.index('id="lines"') < html.index('id="as-cards"') < html.index('id="as-send"')


@pytest.mark.req("AR-18")
def test_a_recognised_reminder_sentence_redraws_the_card_below_the_lines(site: Site) -> None:
    cookie = f"assist_session={site.served.session}; assist_csrf={site.served.csrf}"
    r = site.client.post(
        "/chat",
        headers={"Cookie": cookie, "Accept-Language": "de", "X-Assist-Fragment": "lines"},
        data={"csrf": site.served.csrf, "text": "Erinnere mich morgen um 9 Uhr an den Bericht"},
    )
    assert r.status_code == 200, r.text[:300]
    [(found, parents)] = ancestors(r.text, "data-as-card")
    assert found == "reminder" and "lines" not in parents and "as-cards" in parents


@pytest.mark.req("AR-18")
def test_the_page_script_redraws_the_card_place_with_the_lines() -> None:
    script = (STATIC / "chat.js").read_text(encoding="utf-8")
    assert 'querySelector("#as-cards")' in script
    assert 'getElementById("as-cards")' in script


# -- the page of the person's accounts ------------------------------------------------------


@pytest.mark.req("AR-18")
def test_the_accounts_page_has_one_button_that_adds_an_account(site: Site) -> None:
    html = main_of(site.get("/connections").text)
    actions = re.findall(r'<(?:a|button)\b[^>]*class="pk-btn"[^>]*>\s*Konto hinzufügen\s*<', html)
    assert len(actions) == 1, actions
    # The empty state says there is none yet; the form right below it is the way to add one.
    empty = html.split('data-pk-state="empty"', 1)[1].split("</div>", 1)[0]
    assert "Noch kein Konto." in empty and "pk-btn" not in empty
    # No heading repeats the button's words.
    assert not re.search(r"<h[1-6][^>]*>\s*Konto hinzufügen\s*</h[1-6]>", html)


@pytest.mark.req("AR-18", "NF-11")
@pytest.mark.parametrize(
    ("lang", "label", "hint"),
    [
        (
            "de",
            "Pfad des Kalenders",
            "Nur bei einem Kalender nötig, zum Beispiel <code>/calendars/me/default/</code>",
        ),
        (
            "en",
            "Path of the calendar",
            "Needed for a calendar only, for example <code>/calendars/me/default/</code>",
        ),
    ],
)
def test_the_example_path_of_a_calendar_is_a_help_text(
    site: Site, lang: str, label: str, hint: str
) -> None:
    html = main_of(site.get("/connections", lang).text)
    assert f'<label for="as-path">{label}</label>' in html
    control, text = field(html, "as-path")
    assert 'aria-describedby="as-path-hint"' in control
    assert text == hint


# -- navigation -----------------------------------------------------------------------------


@pytest.mark.req("AR-18")
@pytest.mark.parametrize(
    ("lang", "accounts", "integrations"),
    [("de", "Meine Zugangskonten", "Anbindungen"), ("en", "Linked accounts", "Integrations")],
)
def test_the_navigation_names_accounts_and_integrations_apart(
    site: Site, lang: str, accounts: str, integrations: str
) -> None:
    html = site.get("/connections", lang).text
    labels = nav_of(html)
    assert accounts in labels and integrations in labels
    assert len(labels) == len(set(labels)), labels
    # No two rows end in the same word ("Verbindungen" next to "Anbindungen").
    tails = [label.split()[-1][-8:].lower() for label in labels]
    assert len(tails) == len(set(tails)), labels
    # The page under the row carries the row's name as its title.
    assert re.search(rf"<h1[^>]*>\s*{accounts}\s*</h1>", html)
