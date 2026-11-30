"""Kit 0.1.0 in the assistant: version stamp, served kit files, brand, macros, design gate.

PLT-83 (A5: meta `papaia-kit` on every page), PLT-24-A2 (no own value for a kit
variable, stamp equal to the bill of materials), PLT-25 with Ä-30 (brand label),
oberfl 3.6, 3.7 and 3.8. The browser run of `pk-conform --design` needs the
pages in a browser (scripts/design-check.sh); this file checks without a
browser what that run reads and what decides on its report.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import tomllib
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import check_design
import design_serve
import papaia_kit
import pytest
import yaml
from papaia_kit import contract_dir, ui_dist_dir
from papaia_kit.ui import parse_shell_input, shell_context
from papaia_kit.ui.pages import load_part
from papaia_kit.ui.shell_normalize import normalize_shell
from papaia_kit.ui.specimen import check_specimen_markup, load_specimen

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.routers.ui_settings import ENV
from app.shell import Branding

from .asgi import Client

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.1.0"
STYLESHEET = f"/_kit/{VERSION}/css/papaia-kit.css"
SPRITE = f"/_kit/{VERSION}/icons/sprite.svg"
TOKENS = {"t-anna": Caller("anna", frozenset({"assist-member"}), name="Anna Beispiel")}
ANNA = {
    "Authorization": "Bearer t-anna",
    "Cookie": "assist_csrf=" + "c" * 32,
    "Accept-Language": "de",
}


@dataclass(frozen=True)
class Site:
    client: Client
    headers: dict[str, str]
    pages: dict[str, str]

    def get(self, path: str) -> Any:
        return self.client.get(path, headers=self.headers)


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Site]:
    """assist-api as the design check sees it, with every page of ui/pages.yaml."""
    s = design_serve.build(tmp_path_factory.mktemp("design"), 56999)
    pages = asyncio.run(design_serve.seed(s))
    cookie = "; ".join(f"{k}={v}" for k, v in design_serve.cookies(s).items())
    yield Site(Client(s.app), {"Cookie": cookie, "Accept-Language": "de"}, pages)


def stamp(html: str) -> tuple[list[str], list[str]]:
    metas = re.findall(r'<meta name="papaia-kit" content="([^"]*)">', html)
    sheets = re.findall(r'<link rel="stylesheet" href="([^"]+)">', html)
    return metas, sheets


# -- version ------------------------------------------------------------------------------


def test_the_module_carries_kit_0_2_2() -> None:
    # ASS-44-A2: the design package of the platform in the version the platform
    # sets (kit.lock); Manager and My area carry the same one.
    lock = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))
    assert lock["version"] == VERSION
    assert papaia_kit.__version__ == VERSION


def test_every_page_of_the_list_is_served(site: Site) -> None:
    pages = site.pages
    doc = yaml.safe_load((ROOT / "ui" / "pages.yaml").read_text(encoding="utf-8"))
    paths = [row["path"] for row in doc["pages"] if "path" in row]
    assert list(pages) == paths
    for path in ("/", "/chat", "/rooms", "/rooms/{room_id}", "/settings", "/_kit/specimen"):
        assert path in pages, path


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/chat",
        "/rooms",
        "/rooms/{room_id}",
        "/abilities",
        "/workflows",
        "/toolservers",
        "/delegation",
        "/settings",
        "/connections",
        "/transparency",
        "/help",
        "/_kit/specimen",
    ],
)
def test_every_page_carries_the_kit_version_and_stylesheet(site: Site, path: str) -> None:
    r = site.get(site.pages[path])
    assert r.status_code == 200, r.text[:500]
    metas, sheets = stamp(r.text)
    assert metas == [VERSION]
    assert sheets[0] == STYLESHEET
    assert all(not s.startswith("/_kit/") or s == STYLESHEET for s in sheets)


# -- specimen -----------------------------------------------------------------------------


def test_the_specimen_page_is_the_kits_reference_content_in_the_frame(
    site: Site,
) -> None:
    r = site.get("/_kit/specimen")
    assert r.status_code == 200
    html = r.text
    assert check_specimen_markup(html, load_specimen()) == []
    assert len(re.findall(r"<h1\b", html)) == 1
    assert len(re.findall(r"<main\b", html)) == 1
    assert "<title>Musterseite – Assistant – Musterfirma</title>" in html
    # The reference content links the kit's sprite of the served version.
    assert SPRITE in html


def test_the_specimen_page_needs_the_sign_in() -> None:
    c = Client(create_app(Installation(), StaticVerifier(TOKENS)))
    assert c.get("/_kit/specimen").status_code == 401
    r = c.get("/_kit/specimen", headers={**ANNA, "Accept-Language": "en"})
    assert r.status_code == 200
    assert "<title>Specimen – Assistant – papaia</title>" in r.text


# -- served kit files equal the wheel (PLT-24-A2) -----------------------------------------


def wheel_assets() -> dict[str, bytes]:
    lock = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))
    (entry,) = [f for f in lock["files"] if f["path"].endswith(".whl")]
    out: dict[str, bytes] = {}
    with zipfile.ZipFile(ROOT / entry["path"]) as wheel:
        for name in wheel.namelist():
            match = re.fullmatch(r"papaia_kit/_data/dist/(css|js|icons|fonts)/([^/]+)", name)
            if match and Path(name).suffix in {".css", ".js", ".svg", ".woff2"}:
                out[f"{match.group(1)}/{match.group(2)}"] = wheel.read(name)
    return out


def test_the_served_kit_files_equal_the_vendored_wheel() -> None:
    assets = wheel_assets()
    assert {"css/papaia-kit.css", "js/shell.js", "icons/sprite.svg"} <= set(assets)
    installed = {
        p.relative_to(ui_dist_dir()).as_posix()
        for folder in ("css", "js", "icons", "fonts")
        for p in (ui_dist_dir() / folder).glob("*")
        if p.suffix in {".css", ".js", ".svg", ".woff2"}
    }
    assert installed == set(assets)
    c = Client(create_app(Installation(), StaticVerifier(TOKENS)))
    for name, data in assets.items():
        r = c.get(f"/_kit/{VERSION}/{name}", headers=ANNA)
        assert r.status_code == 200, name
        assert hashlib.sha256(r.content).hexdigest() == hashlib.sha256(data).hexdigest(), name


def kit_variables() -> set[str]:
    sheet = (ui_dist_dir() / "css" / "papaia-kit.css").read_text(encoding="utf-8")
    return set(re.findall(r"(--pk-[a-z0-9-]+)\s*:", sheet))


def test_no_module_stylesheet_defines_a_value_for_a_kit_variable() -> None:
    # ASS-44-A2: no own colour, font or spacing over the kit's, in either scheme.
    names = kit_variables()
    groups = ("--pk-color-", "--pk-radius-", "--pk-font-")
    assert any(n.startswith(g) for n in names for g in groups)
    sheets = sorted((ROOT / "src" / "app").rglob("*.css"))
    assert sheets, "no stylesheet of the module found"
    for sheet in sheets:
        text = re.sub(r"/\*.*?\*/", "", sheet.read_text(encoding="utf-8"), flags=re.S)
        defined = set(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", text))
        assert not defined & names, (sheet.name, sorted(defined & names))
        assert not {d for d in defined if d.startswith("--pk-")}, sheet.name
    # Templates carry no style element or attribute that could set one either.
    for template in (ROOT / "src" / "app" / "templates").rglob("*.html"):
        text = template.read_text(encoding="utf-8")
        assert "<style" not in text and " style=" not in text, template.name


# -- brand (contract/shell/shell.md section 4, Ä-30) --------------------------------------


def brand_link(html: str) -> tuple[str, str]:
    zone = html.split('data-pk-zone="brand"', 1)[1].split("</a>", 1)[0]
    match = re.search(r'aria-label="([^"]*)"', zone)
    assert match is not None
    visible = re.sub(r"<[^>]+>", " ", zone.split(">", 2)[2])
    return match.group(1), " ".join(visible.split())


@pytest.mark.parametrize(
    ("branding", "lang", "name", "label"),
    [
        (Branding("Musterfirma", "Testinstallation"), "de", "Musterfirma Testinstallation",
         "Musterfirma Testinstallation, Übersicht"),
        (Branding("Musterfirma", ""), "de", "Musterfirma", "Musterfirma, Übersicht"),
        (Branding("Musterfirma", "Testinstallation"), "en", "Musterfirma Testinstallation",
         "Musterfirma Testinstallation, overview"),
        (Branding(), "de", "papaia by Fidonis", "papaia by Fidonis, Übersicht"),
    ],
)  # fmt: skip
def test_the_brand_link_is_named_by_its_visible_text(
    branding: Branding, lang: str, name: str, label: str
) -> None:
    c = Client(create_app(Installation(branding=branding), StaticVerifier(TOKENS)))
    for path in ("/", "/chat", "/settings", "/_kit/specimen"):
        html = c.get(path, headers={**ANNA, "Accept-Language": lang}).text
        aria, visible = brand_link(html)
        assert visible == name
        assert aria == label
        # WCAG 2.5.3 (axe label-content-name-mismatch): the name starts with the text.
        assert aria.startswith(visible)


def test_the_brand_of_the_catalog_is_named_by_its_visible_text(
    site: Site,
) -> None:
    for page in site.pages.values():
        aria, visible = brand_link(site.get(page).text)
        assert visible == "Musterfirma Testinstallation"
        assert aria == "Musterfirma Testinstallation, Übersicht"


# -- shell equals the kit's expected outputs (K3) ----------------------------------------


@pytest.mark.parametrize(
    "name",
    sorted(p.stem for p in (contract_dir() / "shell" / "inputs").glob("*.json")),
)
def test_the_rendered_shell_equals_the_kits_expected_output(name: str) -> None:
    # ASS-44-A2: header, sidebar, fonts and colours are the kit's own, without deviation.
    shell = contract_dir() / "shell"
    doc = json.loads((shell / "inputs" / f"{name}.json").read_text(encoding="utf-8"))
    html = ENV.get_template("base.html").render(pk=shell_context(parse_shell_input(doc)))
    expected = (shell / "expected" / f"{name}.html").read_text(encoding="utf-8")
    assert normalize_shell(html) == normalize_shell(expected)


# -- kit macros in the module's environment (extend_environment) --------------------------


def test_the_environment_offers_the_kit_macros_with_the_served_sprite() -> None:
    assert "pk_ui" in ENV.globals and "pk_text" in ENV.globals
    html = ENV.from_string(
        '{% import "pk/components.html" as pk with context %}'
        '{{ pk.button("Speichern", variant="primary", type="submit") }}{{ pk.icon("check") }}'
    ).render(pk_lang="de", pk_csrf="t" * 16)
    assert re.search(r'<button[^>]*type="submit"', html)
    assert "Speichern" in html
    assert f"{SPRITE}#" in html


def test_kit_macros_escape_values() -> None:
    html = ENV.from_string(
        '{% import "pk/components.html" as pk with context %}{{ pk.button(label) }}'
    ).render(pk_lang="de", label="<b>x</b>")
    assert "<b>" not in html and "&lt;b&gt;" in html


def test_own_templates_win_over_the_kits() -> None:
    _, filename, _ = ENV.loader.get_source(ENV, "base.html")  # type: ignore[union-attr]
    assert filename is not None
    assert Path(filename).parent == ROOT / "src" / "app" / "templates"


# -- page list and known design findings -------------------------------------------------


def test_the_page_list_is_a_valid_part_of_the_kit() -> None:
    part = load_part((ROOT / "ui" / "pages.yaml").read_bytes())
    assert part["module"] == "assistant"
    assert {row["module"] for row in part["pages"]} == {"assistant"}
    assert {"state": "no_access"}.items() <= next(r for r in part["pages"] if "state" in r).items()


def known_entries() -> list[check_design.KnownEntry]:
    return check_design.parse_known((ROOT / "ui" / "design-known.yaml").read_text("utf-8"))


def test_design_known_list_is_well_formed() -> None:
    paths = set(design_serve.page_paths())
    for entry in known_entries():
        assert entry.page in paths, entry.page
        assert entry.check in check_design.CHECKS, entry.check
        # Only findings that the page rebuild of this module removes may wait.
        assert re.fullmatch(r"ASSIST-[0-9]{3}|Fidonis/papaia-assist#[0-9]+", entry.ticket)


def test_a11y_known_list_accepts_nothing_yet() -> None:
    text = (ROOT / "ui" / "a11y-known.yaml").read_text(encoding="utf-8")
    assert yaml.safe_load(text) in (None, [])


GOOD = """\
# comment
- check: measure
  page: /settings
  ticket: ASSIST-034
  reason: the settings text runs wider than the measure until the rebuild
"""


def test_parse_known_reads_the_form() -> None:
    (entry,) = check_design.parse_known(GOOD)
    assert entry == check_design.KnownEntry(
        check="measure",
        page="/settings",
        ticket="ASSIST-034",
        reason="the settings text runs wider than the measure until the rebuild",
    )
    assert check_design.parse_known("# nothing\n") == []


@pytest.mark.parametrize(
    "text",
    [
        GOOD.replace("check: measure", "rule: measure"),  # unknown field
        GOOD.replace("  ticket: ASSIST-034\n", ""),  # missing field
        GOOD + "  ticket: ASSIST-035\n",  # field twice
        GOOD.replace("page: /settings", "page: settings"),  # page form
        GOOD.replace("ticket: ASSIST-034", "ticket: soon"),  # ticket form
        GOOD.replace("check: measure", "check: Measure!"),  # check form
        GOOD.replace("reason: the settings text runs wider than the measure until the rebuild",
                     "reason: short"),  # reason too short
        GOOD + GOOD.replace("# comment\n", ""),  # duplicate check and page
        "  check: measure\n",  # no leading entry
        GOOD.replace("check: measure", "check: [measure]"),  # flow value
        GOOD.replace("page: /settings", 'page: "/\\x"'),  # escape in quotes
        "x" * (check_design.MAX_FILE + 1),  # too large
    ],
)  # fmt: skip
def test_parse_known_rejects_malformed_lists(text: str) -> None:
    with pytest.raises(check_design.KnownListError):
        check_design.parse_known(text)


# -- gate over the pk-conform report -----------------------------------------------------


def report(
    findings: dict[tuple[str, str, str], list[str]] | None = None, *, a11y_ok: bool = True
) -> dict[str, Any]:
    pages = []
    for page in ("/", "/settings"):
        for theme in ("light", "dark"):
            for viewport in ("desktop", "mobile"):
                checks = (findings or {}).get((page, theme, viewport), [])
                pages.append(
                    {
                        "page": page,
                        "theme": theme,
                        "viewport": viewport,
                        "findings": [{"check": c, "message": f"{c} off"} for c in checks],
                    }
                )
    failed = any((findings or {}).values()) or not a11y_ok
    return {
        "format": "papaia.pk-design/1",
        "status": "fail" if failed else "pass",
        "pages": pages,
        "a11y": {"ok": a11y_ok, "blocking": [], "unlisted": [], "listed": [], "stale": []},
    }


KNOWN = check_design.parse_known(GOOD)


def test_gate_passes_a_clean_report() -> None:
    result = check_design.evaluate(report(), [])
    assert result.ok and not result.listed


def test_gate_accepts_listed_findings_in_any_theme_and_width() -> None:
    doc = report(
        {
            ("/settings", "light", "desktop"): ["measure"],
            ("/settings", "dark", "mobile"): ["measure"],
        }
    )
    result = check_design.evaluate(doc, KNOWN)
    assert result.ok
    assert len(result.listed) == 2


def test_gate_fails_unlisted_findings_and_stale_entries() -> None:
    result = check_design.evaluate(report({("/", "dark", "mobile"): ["font"]}), KNOWN)
    assert not result.ok
    assert [(f.page, f.check) for f in result.unlisted] == [("/", "font")]
    assert result.stale == KNOWN


def test_gate_fails_on_the_accessibility_part() -> None:
    result = check_design.evaluate(report(a11y_ok=False), [])
    assert not result.ok and result.a11y_failed


def test_gate_matches_templated_page_paths() -> None:
    known = check_design.parse_known(GOOD.replace("page: /settings", 'page: "/rooms/{room_id}"'))
    doc = report()
    doc["pages"].append(
        {
            "page": "/rooms/" + "a" * 32,
            "theme": "light",
            "viewport": "desktop",
            "findings": [{"check": "measure", "message": "wide"}],
        }
    )
    assert check_design.evaluate(doc, known).ok
    doc["pages"][-1]["page"] = "/rooms/" + "a" * 32 + "/members"
    assert not check_design.evaluate(doc, known).ok


@pytest.mark.parametrize(
    "doc",
    [
        {},
        {"format": "papaia.pk-design/2", "status": "pass", "pages": [], "a11y": {"ok": True}},
        {"format": "papaia.pk-design/1", "status": "pass", "pages": "x", "a11y": {"ok": True}},
        {"format": "papaia.pk-design/1", "status": "pass", "pages": [], "a11y": {}},
        {
            "format": "papaia.pk-design/1",
            "status": "pass",
            "pages": [{"page": "/", "theme": "light", "viewport": "desktop", "findings": [1]}],
            "a11y": {"ok": True},
        },
    ],
)
def test_gate_rejects_malformed_reports(doc: dict[str, Any]) -> None:
    with pytest.raises(check_design.ReportError):
        check_design.evaluate(doc, [])


def test_gate_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    known = tmp_path / "design-known.yaml"
    known.write_text(GOOD, encoding="utf-8")
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report({("/settings", "light", "desktop"): ["measure"]})), "utf-8")
    assert check_design.main(["--report", str(path), "--known", str(known)]) == 0
    path.write_text(json.dumps(report({("/", "light", "desktop"): ["font"]})), "utf-8")
    assert check_design.main(["--report", str(path), "--known", str(known)]) == 1
    err = capsys.readouterr().err
    assert "font" in err and "stale" in err
    path.write_text("{", encoding="utf-8")
    assert check_design.main(["--report", str(path), "--known", str(known)]) == 2
    assert check_design.main(["--report", str(tmp_path / "missing"), "--known", str(known)]) == 2


# -- the pages for the browser run -------------------------------------------------------


def test_design_serve_draws_a_session_per_run_for_the_loopback_only(tmp_path: Path) -> None:
    one = design_serve.build(tmp_path / "a", 56998)
    two = design_serve.build(tmp_path / "b", 56998)
    assert one.token != two.token and len(one.token) >= 32
    state = design_serve.storage_state(one)
    assert state["origins"] == []
    assert {c["name"] for c in state["cookies"]} == {"assist_session", "assist_csrf"}
    for cookie in state["cookies"]:
        assert cookie["domain"] == "127.0.0.1"
        assert cookie["httpOnly"] is True and cookie["secure"] is False
    assert one.session not in (two.session, one.token)
    assert {c["value"] for c in state["cookies"]} == {one.session, one.csrf}
    # The usual stand-in tokens of the tests sign nobody in here: off to the sign-in.
    assert Client(one.app).get("/", headers=ANNA).status_code == 303


@pytest.mark.parametrize("port", [0, 80, 1023, 65536])
def test_design_serve_takes_unprivileged_ports_only(tmp_path: Path, port: int) -> None:
    with pytest.raises(ValueError, match="port"):
        design_serve.build(tmp_path, port)


def test_design_serve_shows_the_test_branding_with_its_logo(
    site: Site,
) -> None:
    html = site.get("/").text
    match = re.search(r'src="(/_kit/brand/logo[^"]*)"', html)
    assert match is not None
    logo = site.get(match.group(1).replace("&amp;", "&"))
    assert logo.status_code == 200
    assert logo.headers["content-type"] == "image/svg+xml"
