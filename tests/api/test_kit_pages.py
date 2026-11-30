"""Every page of the assistant built from the kit's components (F-ASS-34, F-ASS-35, RE-70).

ASS-46 (first, empty and error states), PLT-76 (patterns 1 to 9: list rows,
badges, the actions menu, the dialog of a destructive action, the state page),
PLT-75 (labelled fields, `aria-required`). The pages come from the stand-ins of
the design check (tests/design_serve.py), so this file reads what the browser
run of `pk-conform --design` sees; the browser run itself is scripts/design-check.sh.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import design_serve
import papaia_kit
import pytest

from .asgi import Client
from .test_pages import page_client, signed_in

ROOT = Path(__file__).resolve().parents[2]
# The module's own boxes before the rebuild; none may remain on a page or in the sheet.
OLD = ("as-card", "as-item", "as-badge", "as-notice", "as-lead", "as-row", "as-stack")


@dataclass(frozen=True)
class Site:
    client: Client
    served: design_serve.Served
    pages: dict[str, str]

    def get(self, path: str, session: str | None = None) -> Any:
        cookie = f"assist_session={session or self.served.session}; assist_csrf={self.served.csrf}"
        return self.client.get(path, headers={"Cookie": cookie, "Accept-Language": "de"})


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Site]:
    served = design_serve.build(tmp_path_factory.mktemp("kit-pages"), 56997)
    pages = asyncio.run(design_serve.seed(served))
    yield Site(Client(served.app), served, pages)


def main_of(html: str) -> str:
    """The content of `main`: what the page draws inside the kit's frame."""
    return html.split('id="pk-main"', 1)[1].split("</main>", 1)[0]


def classes(html: str) -> set[str]:
    return {c for attr in re.findall(r'class="([^"]*)"', html) for c in attr.split()}


# Per page the kit components it is built from (oberfl 3.5).
COMPONENTS = {
    "/": {"pk-lead", "pk-section-head", "pk-list", "pk-list-row", "pk-list-link"},
    "/chat": {"pk-lead", "pk-field", "as-bubble"},
    "/rooms": {"pk-section-head", "pk-list-row", "pk-alert", "pk-field"},
    "/rooms/{room_id}": {"pk-section-head", "pk-list-row", "pk-menu", "pk-field", "pk-empty"},
    "/abilities": {"pk-lead", "pk-section-head", "pk-card", "pk-badge", "pk-list-row"},
    "/connections": {"pk-lead", "pk-section-head", "pk-empty"},
    "/settings": {"pk-lead", "pk-section-head", "pk-field"},
    "/transparency": {"pk-lead", "pk-section-head", "pk-empty"},
    "/delegation": {"pk-card", "pk-field", "pk-form-actions"},
    "/workflows": {"pk-lead", "pk-list-row", "pk-badge", "pk-menu"},
    "/toolservers": {"pk-lead", "pk-card", "pk-badge", "pk-menu", "pk-alert", "pk-list-row"},
    "/help": {"pk-grid", "pk-card"},
}


@pytest.mark.req("AR-18")
@pytest.mark.parametrize("path", list(COMPONENTS))
def test_every_page_is_built_from_the_kits_components(site: Site, path: str) -> None:
    r = site.get(site.pages[path])
    assert r.status_code == 200, r.text[:500]
    found = classes(main_of(r.text))
    assert COMPONENTS[path] <= found, sorted(COMPONENTS[path] - found)
    assert not found & set(OLD), sorted(found & set(OLD))


def test_the_module_sheet_no_longer_draws_its_own_boxes() -> None:
    sheet = (ROOT / "src" / "app" / "static" / "assist.css").read_text(encoding="utf-8")
    for name in OLD:
        assert not re.search(rf"\.{name}\b", sheet), name


def test_no_design_finding_waits_for_a_ticket() -> None:
    """ui/design-known.yaml holds no entry after the rebuild (the CI job `design`)."""
    lines = (ROOT / "ui" / "design-known.yaml").read_text(encoding="utf-8").splitlines()
    assert [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")] == []


@pytest.mark.req("NF-11")
@pytest.mark.parametrize("path", ["/chat", "/rooms", "/rooms/{room_id}", "/settings"])
def test_every_field_has_its_label_and_says_it_is_required(site: Site, path: str) -> None:
    html = main_of(site.get(site.pages[path]).text)
    controls = re.findall(r"<(input|textarea|select)\b([^>]*)>", html)
    labels = set(re.findall(r'<label for="([^"]+)"', html))
    seen = 0
    for tag, attrs in controls:
        if 'type="hidden"' in attrs:
            continue
        seen += 1
        ident = re.search(r'\bid="([^"]+)"', attrs)
        assert ident and ident[1] in labels, (tag, attrs)
        if re.search(r"\brequired\b", attrs) and 'type="radio"' not in attrs:
            assert 'aria-required="true"' in attrs, attrs
    assert seen
    if 'required aria-required="true"' in html:
        assert "(Pflicht)" in html


@pytest.mark.req("AR-18")
def test_settings_levels_are_radio_groups_of_the_field_pattern(site: Site) -> None:
    html = main_of(site.get("/settings").text)
    assert "pk-table" not in html
    groups = re.findall(
        r'<fieldset class="pk-field" role="radiogroup"[^>]*>\s*<legend>([^<]+)</legend>', html
    )
    assert "Mails markieren" in groups and "Lernen" in groups and "In Gruppenräumen" in groups
    hint = re.search(r'id="as-assistant-name"[^>]*aria-describedby="as-assistant-name-hint"', html)
    assert hint


# -- first and empty states (ASS-46) --------------------------------------------------------


@pytest.mark.req("AR-18")
def test_the_overview_leads_into_the_first_conversation() -> None:
    c, _ = page_client()
    html = main_of(c.get("/", headers=signed_in(**{"Accept-Language": "de"})).text)
    assert 'data-pk-state="empty"' in html
    assert "Sie haben noch nicht mit Ihrem Assistant gesprochen." in html
    assert re.search(r'<a class="pk-btn"[^>]*href="/chat">Gespräch öffnen</a>', html)


@pytest.mark.req("AR-18")
def test_the_overview_lists_the_recent_conversations(site: Site) -> None:
    html = main_of(site.get("/").text)
    assert "Letzte Gespräche" in html and 'data-pk-state="empty"' not in html
    room = site.pages["/rooms/{room_id}"]
    assert f'<a class="pk-list-link" href="{room}">Projekt Nord</a>' in html
    assert '<a class="pk-list-link" href="/chat">Gespräch</a>' in html


@pytest.mark.req("AR-18")
def test_the_first_state_of_the_chat_offers_at_most_five_examples() -> None:
    c, _ = page_client()
    html = c.get("/chat/lines", headers=signed_in(**{"Accept-Language": "de"})).text
    examples = re.findall(r'data-as-example="([^"]+)"', html)
    assert 3 <= len(examples) <= 5
    assert 'class="pk-section-head"' in html and 'type="button"' in html


# -- dialog of a destructive action (pattern 5, PLT-62-A4) -----------------------------------


def _entry(site: Site) -> tuple[str, str]:
    room = site.pages["/rooms/{room_id}"]
    [entry] = re.findall(r'id="e-([0-9a-f]{32})"', site.get(room).text)
    return room, entry


@pytest.mark.req("AR-18")
def test_delete_of_a_room_entry_asks_in_the_kits_dialog_with_cancel_focused(site: Site) -> None:
    room, entry = _entry(site)
    html = main_of(site.get(room).text)
    assert "pk-dialog" not in html
    assert f'href="{room}?delete={entry}#as-dialog" data-pk-destructive' in html
    html = main_of(site.get(f"{room}?delete={entry}").text)
    dialog = html.split('<dialog class="pk-dialog', 1)[1].split("</dialog>", 1)[0]
    assert "„Abgabe der Unterlagen bis Freitag.“ löschen?" in dialog
    assert "wird endgültig gelöscht." in dialog
    assert f'action="{room}/memory/{entry}/delete"' in dialog
    assert 'data-operation="room_memory_delete"' in dialog
    cancel, delete = dialog.index(">Abbrechen<"), dialog.index(">Löschen<")
    assert cancel < delete
    assert dialog[:cancel].rsplit("<a ", 1)[1].rstrip().endswith("autofocus")
    assert 'name="csrf"' in dialog and "pk_csrf" not in dialog


@pytest.mark.req("AR-18")
@pytest.mark.parametrize("step", ["delete", "change"])
def test_an_unknown_or_foreign_id_opens_no_dialog(site: Site, step: str) -> None:
    room, _ = _entry(site)
    for value in ("0" * 32, "<script>", ""):
        html = main_of(site.get(f"{room}?{step}={value}").text)
        assert "pk-dialog" not in html and "<script>" not in html


@pytest.mark.req("AR-18")
def test_change_of_a_room_entry_is_the_dialog_with_the_field_pattern(site: Site) -> None:
    room, entry = _entry(site)
    html = main_of(site.get(f"{room}?change={entry}").text)
    dialog = html.split('<dialog class="pk-dialog', 1)[1].split("</dialog>", 1)[0]
    assert f'action="{room}/memory/{entry}"' in dialog
    assert re.search(r'<textarea id="as-e-[0-9a-f]{32}" name="text" maxlength="2000"', dialog)
    assert "Abgabe der Unterlagen bis Freitag." in dialog


@pytest.mark.req("AR-18", "SE-03")
def test_revoking_a_grant_asks_in_the_kits_dialog_first() -> None:
    c, s = page_client()
    gid = s.grants.grant("anna", "mail", b"x", session_of="anna")
    head = signed_in(**{"Accept-Language": "de"})
    html = main_of(c.get("/transparency", headers=head).text)
    assert f'href="/transparency?revoke={gid}#as-dialog"' in html and "pk-dialog" not in html
    assert 'action="/transparency/revoke"' not in html
    html = main_of(c.get(f"/transparency?revoke={gid}", headers=head).text)
    assert "„mail“ löschen?" in html and 'action="/transparency/revoke"' in html
    assert f'name="grant" value="{gid}"' in html
    r = c.post("/transparency/revoke", headers=head, data={"csrf": "c1", "grant": gid})
    assert r.status_code == 303 and gid not in c.get("/transparency", headers=head).text


# -- state page "no access" (ASS-46, PLT-82) ------------------------------------------------


@pytest.mark.req("AR-18")
def test_a_person_without_a_module_role_gets_the_kits_state_page(site: Site) -> None:
    r = site.get("/chat", session=site.served.refused_session)
    assert r.status_code == 403 and r.headers["content-type"].startswith("text/html")
    html = r.text
    assert '<div class="pk-state-page">' in html and "<h1>Kein Zugang</h1>" in html
    assert "Sie haben keinen Zugang zu Assistant." in html
    assert f"<code>{r.headers['x-correlation-id']}</code>" in html
    assert f'<meta name="papaia-kit" content="{papaia_kit.__version__}">' in html
    nav = html.split('data-pk-zone="nav"', 1)[1].split("</nav>", 1)[0]
    assert 'href="/chat"' not in nav and 'href="/rooms"' not in nav
    assert "Anna" not in html and "Projekt Nord" not in html


@pytest.mark.req("SE-56")
def test_the_state_page_loads_only_the_kits_files_without_a_role(site: Site) -> None:
    refused, cookie = site.served.refused, site.served.refused_session
    sheet = f"/_kit/{papaia_kit.__version__}/css/papaia-kit.css"
    assert site.get(sheet, session=cookie).status_code == 200
    assert site.get("/static/assist.css", session=cookie).status_code == 200
    r = site.client.get("/api/v1/me/settings", headers={"Authorization": f"Bearer {refused}"})
    assert r.status_code == 403 and r.json()["code"] == "ASSIST-API-FORBIDDEN"
    assert site.get("/static/chat.js", session=cookie).status_code == 403
    r = site.client.post(
        "/_kit/appearance",
        headers={"Cookie": f"assist_session={cookie}"},
        data={"appearance": "dark"},
    )
    assert r.status_code == 403


# -- texts of a person or a system reach the macros cleaned ---------------------------------


def test_shown_makes_any_text_a_text_the_kit_takes() -> None:
    from app.routers.ui_settings import shown  # noqa: PLC0415

    assert shown("Projekt\u200bNord\nTeam") == "Projekt Nord Team"
    assert shown("") == "–" and shown(None) == "–" and shown("\u200b") == "–"
    assert len(shown("x" * 5000)) == 2000


@pytest.mark.req("AR-18")
def test_a_room_name_with_a_hidden_character_is_refused_before_any_page_shows_it() -> None:
    c, s = page_client()
    from app.core.group_rooms import GroupRooms, MemoryRoomStore, RoomError  # noqa: PLC0415

    s.rooms = GroupRooms(MemoryRoomStore())
    with pytest.raises(RoomError):
        asyncio.run(s.rooms.create("anna", "Anna", "Nord\u200bTeam"))
    room = asyncio.run(s.rooms.create("anna", "Anna", "Nord " * 16))
    head = signed_in(**{"Accept-Language": "de"})
    for path in ("/", "/rooms"):
        r = c.get(path, headers=head)
        assert r.status_code == 200 and f'href="/rooms/{room.id}"' in r.text
