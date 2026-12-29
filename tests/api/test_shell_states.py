"""The kit's frame, the fixed texts and the states of the pages (ADR 0045).

Platform requirements: ASS-44 (frame of the kit, switcher from the catalog, no
own frame), ASS-45 (first use with example sentences), ASS-46 (loading, empty
and error states in the kit's patterns 6, 7 and 8), PLT-24 and PLT-25 (kit and
shell contract).
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import papaia_kit
import pytest
import yaml
from papaia_kit import ui_dist_dir
from papaia_kit.errors import find_forbidden_patterns
from papaia_kit.ui import messages as kit_messages
from standins.connect import StandInPersonRegistry

from app import states
from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.codec import encode_send, signed
from app.channels.web import MemoryWebChat
from app.routers.chrome import current_path

from .asgi import Client
from .platform import platform

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "src" / "app" / "static"
SECRET = "whsec_" + "QkJC" * 8
TOKEN = "f" * 43
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"}), name="Anna Beispiel"),
    "t-sara": Caller("sara", frozenset({"assist-member", "studio-member"})),
}
PAGES = ["/", "/chat", "/abilities", "/connections", "/settings", "/transparency", "/help"]


class Core:
    def __init__(self, *, up: bool = True) -> None:
        self.events: list[dict[str, Any]] = []
        self.up = up

    async def deliver(self, event: dict[str, Any]) -> bool:
        if self.up:
            self.events.append(event)
        return self.up


def client(**kw: Any) -> tuple[Client, Installation, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    kw.setdefault("core", Core())
    s = Installation(
        chat=MemoryWebChat(),
        channel_secret=SECRET,
        audit=AuditLog(emit=rows.append),
        **kw,
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, rows


def as_(who: str = "anna", lang: str = "de", **extra: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer t-{who}",
        "Cookie": f"assist_csrf={TOKEN}",
        "Accept-Language": lang,
        **extra,
    }


def fragment(**extra: str) -> dict[str, str]:
    return as_(**{"X-Assist-Fragment": "lines", **extra})


def answer(c: Client, text: str, key: str, *, code: str = "", cid: str = "c0ffee-77") -> int:
    body, headers = signed(
        encode_send("web:anna", text, key, source="assist-core", code=code),
        SECRET,
        now=int(time.time()),
    )
    headers["X-Correlation-Id"] = cid
    return c.post("/channel/send", content=body, headers=headers).status_code


# --- frame (ASS-44, PLT-25) ---------------------------------------------------


@pytest.mark.req("AR-18")
@pytest.mark.parametrize("path", PAGES)
def test_every_page_is_framed_by_the_kit_and_has_one_main_and_one_heading(path: str) -> None:
    # The page "Linked accounts" exists only with the platform's registry.
    c, _, _ = client(platform=platform(), connections=StandInPersonRegistry())
    r = c.get(path, headers=as_())
    assert r.status_code == 200
    html = r.text
    assert f'<meta name="papaia-kit" content="{papaia_kit.__version__}">' in html
    assert f'href="/_kit/{papaia_kit.__version__}/css/papaia-kit.css"' in html
    assert f'src="/_kit/{papaia_kit.__version__}/js/shell.js"' in html
    assert len(re.findall(r"<main\b", html)) == 1 and 'id="pk-main"' in html
    assert len(re.findall(r"<h1\b", html)) == 1
    assert re.search(r"<title>[^<]+ – Assistant – papaia</title>", html)
    # No frame, no inline script or style of its own; no leftovers of the old one.
    assert "<style" not in html and not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert " style=" not in html
    for old in ("btn-primary", "bg-base-100", "hx-get", "x-data", "/static/app.css"):
        assert old not in html, old


@pytest.mark.req("AR-18")
def test_the_switcher_lists_the_modules_of_the_catalog_for_the_persons_roles() -> None:
    c, _, _ = client(platform=platform())
    anna = c.get("/chat", headers=as_("anna")).text
    sara = c.get("/chat", headers=as_("sara")).text
    assert 'href="https://chat.example.org/"' in anna
    # Studio is visible for studio members only; the list is display, not a right.
    assert "https://studio.example.org/" not in anna
    assert "https://studio.example.org/" in sara
    # Rows into My area come from the catalog's targets, with the origin.
    assert "https://portal.example.org/me/memory?from=assistant:home:-" in anna


@pytest.mark.req("AR-18")
def test_without_a_catalog_the_frame_shows_the_module_alone() -> None:
    c, _, _ = client()
    html = c.get("/chat", headers=as_()).text
    assert "example.org" not in html
    assert 'href="/chat"' in html and 'href="/settings"' in html


@pytest.mark.req("AR-18")
def test_a_broken_catalog_leaves_the_frame_without_switcher(tmp_path: Path) -> None:
    from app.shell import PlatformCatalog  # noqa: PLC0415

    broken = tmp_path / "services.json"
    broken.write_text('{"format": "nonsense"}', encoding="utf-8")
    c, _, _ = client(platform=PlatformCatalog(broken))
    r = c.get("/chat", headers=as_())
    assert r.status_code == 200 and "example.org" not in r.text


@pytest.mark.req("AR-18")
def test_the_list_of_other_services_is_no_setting_any_more() -> None:
    for path in (ROOT / "src", ROOT / ".env.example", ROOT / "deploy"):
        files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
        for f in files:
            assert "ASSIST_SUITE" not in f.read_text(encoding="utf-8", errors="replace"), f


@pytest.mark.req("AR-18")
def test_the_administration_rows_appear_for_the_administration_only() -> None:
    gate = object()
    rows = Installation(tool_gate=gate)
    admin = {"t-erik": Caller("erik", frozenset({"assist-member", "assist-admin"}))}
    c = Client(create_app(rows, StaticVerifier({**TOKENS, **admin})))
    assert 'href="/toolservers"' in c.get("/chat", headers=as_("erik")).text
    assert 'href="/toolservers"' not in c.get("/chat", headers=as_("anna")).text


# --- assets and settings of the frame ------------------------------------------


@pytest.mark.req("AR-18", "SE-56")
def test_the_kit_assets_are_served_for_the_installed_version_only() -> None:
    c, _, _ = client()
    css = c.get(f"/_kit/{papaia_kit.__version__}/css/papaia-kit.css", headers=as_())
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert "immutable" in css.headers["cache-control"]
    assert css.content == (ui_dist_dir() / "css" / "papaia-kit.css").read_bytes()
    for bad in (
        "/_kit/0.0.1/css/papaia-kit.css",
        f"/_kit/{papaia_kit.__version__}/keycloak/x.css",
        f"/_kit/{papaia_kit.__version__}/css/..%2F..%2FSHA256SUMS",
        f"/_kit/{papaia_kit.__version__}/js/papaia-kit.css",
        f"/_kit/{papaia_kit.__version__}/css/missing.css",
    ):
        assert c.get(bad, headers=as_()).status_code == 404, bad
    # Without a session the assets are not served either (SE-56).
    assert c.get(f"/_kit/{papaia_kit.__version__}/js/shell.js").status_code == 401


@pytest.mark.req("AR-18", "SE-56")
@pytest.mark.parametrize(
    ("kind", "value", "cookie"),
    [
        ("sidebar", "collapsed", "pk_sidebar=collapsed"),
        ("appearance", "dark", "pk_appearance=dark"),
        ("language", "en", "pk_lang=en"),
    ],
)
def test_a_setting_of_the_frame_is_kept_for_the_browser_and_audited(
    kind: str, value: str, cookie: str
) -> None:
    # ASS-44-A2: the switch for the colour scheme is there and kept in the kit's
    # cookie, which every module of the platform reads.
    c, _, rows = client()
    r = c.post(
        f"/_kit/{kind}",
        headers=as_(Referer="http://api/settings?x=1"),
        data={"pk_csrf": TOKEN, kind: value},
    )
    assert r.status_code == 303 and r.headers["location"] == "/settings?x=1"
    assert cookie in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    [row] = rows
    assert row["format"] == "papaia.audit/1" and row["operation"] == f"frame_{kind}"
    assert row["sub"] == "anna" and row["effect"] == "write" and row["result"] == "allowed"
    assert value not in {str(v) for v in row.values()}


@pytest.mark.req("SE-56")
@pytest.mark.parametrize(
    ("data", "status"),
    [
        ({"sidebar": "collapsed"}, 403),
        ({"pk_csrf": "g" * 43, "sidebar": "collapsed"}, 400),
        ({"pk_csrf": TOKEN, "sidebar": "wide"}, 400),
        ({"pk_csrf": TOKEN, "sidebar": "collapsed", "theme": "dark"}, 400),
        ({"pk_csrf": TOKEN}, 400),
    ],
)
def test_a_setting_of_the_frame_takes_the_token_and_one_known_value_only(
    data: dict[str, str], status: int
) -> None:
    c, _, rows = client()
    r = c.post("/_kit/sidebar", headers=as_(), data=data)
    assert r.status_code == status and "set-cookie" not in r.headers and rows == []


@pytest.mark.req("SE-56")
def test_a_setting_of_the_frame_returns_to_own_pages_only() -> None:
    c, _, _ = client()
    for referer in ("https://evil.example/settings", "//evil.example/", "http://api/_kit/x"):
        r = c.post(
            "/_kit/appearance",
            headers=as_(Referer=referer),
            data={"pk_csrf": TOKEN, "appearance": "light"},
        )
        assert r.status_code == 303 and r.headers["location"] == "/", referer


@pytest.mark.req("AR-18")
def test_the_browser_language_setting_drops_the_chosen_language() -> None:
    c, _, _ = client()
    r = c.post("/_kit/language", headers=as_(), data={"pk_csrf": TOKEN, "language": "browser"})
    assert r.status_code == 303 and 'pk_lang=""' in r.headers["set-cookie"]


@pytest.mark.req("SE-56")
def test_signing_out_from_the_account_menu_needs_the_token() -> None:
    c, _, _ = client()
    assert c.post("/auth/logout", headers=as_(), data={}).status_code == 403
    r = c.post("/auth/logout", headers=as_(), data={"pk_csrf": TOKEN})
    assert r.status_code == 303 and r.headers["location"] == "/signout"


@pytest.mark.req("AR-18")
def test_the_module_stylesheet_uses_the_kits_variables_and_defines_none() -> None:
    sheet = (STATIC / "assist.css").read_text(encoding="utf-8")
    kit = (ui_dist_dir() / "css" / "papaia-kit.css").read_text(encoding="utf-8")
    assert not re.search(r"--pk-[a-z0-9-]+\s*:", sheet)
    used = set(re.findall(r"var\((--pk-[a-z0-9-]+)\)", sheet))
    assert used and all(f"{v}:" in kit for v in used), used - {v for v in used if f"{v}:" in kit}
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b|rgb\(", sheet), "colours come from the kit"


# --- first use and empty states (ASS-45, ASS-46 pattern 6) ------------------------


@pytest.mark.req("AR-18")
def test_the_first_conversation_offers_examples_that_fill_the_field_only() -> None:
    c, s, _ = client()
    html = c.get("/chat", headers=as_()).text
    buttons = re.findall(r"<button[^>]*data-as-example=\"([^\"]+)\"[^>]*>", html)
    assert 1 <= len(buttons) <= 5  # noqa: PLR2004
    assert "Was steht heute in meinem Kalender?" in buttons
    for tag in re.findall(r"<button[^>]*data-as-example[^>]*>", html):
        assert 'type="button"' in tag
    script = (STATIC / "chat.js").read_text(encoding="utf-8")
    assert "data-as-example" in script and "field.value" in script
    assert s.core.events == []  # type: ignore[union-attr]
    c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": "Hallo"})
    assert "data-as-example" not in c.get("/chat/lines", headers=as_()).text


@pytest.mark.req("AR-18")
@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("/transparency", "Sie haben Ihrem Assistant keine Vollmacht erteilt."),
        ("/connections", "Noch kein Konto."),
    ],
)
def test_an_empty_list_shows_one_sentence_in_pattern_6(path: str, text: str) -> None:
    c, _, _ = client(connections=StandInPersonRegistry())
    html = c.get(path, headers=as_()).text
    # The kit's empty state (pattern 6): its symbol, then the one sentence.
    empties = re.findall(
        r'<div class="pk-empty" data-pk-state="empty"[^>]*>\s*<svg[^>]*>.*?</svg>\s*<p>([^<]+)</p>',
        html,
        re.DOTALL,
    )
    assert text in empties


# --- loading (pattern 7) -------------------------------------------------------


@pytest.mark.req("AR-18", "NF-06")
def test_an_awaited_answer_shows_the_loading_state_with_its_second_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c, s, _ = client()
    r = c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": "Hallo"})
    assert 'class="pk-loading" data-pk-state="loading" aria-busy="true"' in r.text
    slow = kit_messages.text("patterns", "de", "loading_slow")
    assert slow not in r.text
    start = time.time()
    monkeypatch.setattr(time, "time", lambda: start + 11)
    later = c.get("/chat/lines?have=1-1", headers=as_())
    assert later.status_code == 200 and slow in later.text
    assert 'data-as-poll="/chat/lines?have=1-2"' in later.text
    assert c.get("/chat/lines?have=1-2", headers=as_()).status_code == 204


@pytest.mark.req("AR-18", "NF-06")
def test_after_30_seconds_the_window_stops_waiting_and_says_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c, s, _ = client()
    c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": "Hallo"})
    start = time.time()
    monkeypatch.setattr(time, "time", lambda: start + 31)
    html = c.get("/chat/lines", headers=as_()).text
    assert "data-waiting" not in html
    assert 'data-as-code="ASSIST-MODEL-UNAVAILABLE"' in html
    assert "weil das Modell nicht geantwortet hat" in html


# --- errors in the conversation (pattern 8) ------------------------------------


def _parts(html: str) -> dict[str, str]:
    """The parts of the first message of pattern 8, in their order."""
    block = html.split('<div class="pk-error" role="alert"', 1)[1].split("</div>", 1)[0]
    found = re.findall(r'data-pk-part="(\w+)"', block)
    assert found in (["what", "consequence", "todo", "id"], ["what", "todo", "id"]), found
    span = re.search(r'<span data-pk-part="consequence">(.*?)</span>', block, re.S)
    rest = re.sub(r'<span data-pk-part="consequence">.*?</span>', "", block, flags=re.S)
    parts = {
        k: re.sub(r"<[^>]+>", "", v).strip()
        for k, v in re.findall(r'<p data-pk-part="(\w+)">(.*?)</p>', rest, re.S)
    }
    if span:
        parts["consequence"] = span.group(1).strip()
    return parts


@pytest.mark.req("AR-15", "AR-18")
def test_a_model_error_of_the_core_is_shown_in_pattern_8_with_its_reference() -> None:
    c, s, _ = client()
    c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": "Hallo"})
    said = "Das heutige Modellbudget ist aufgebraucht."
    assert answer(c, said, "k1", code="ASSIST-MODEL-BUDGET") == 200
    html = c.get("/chat/lines", headers=as_()).text
    assert "data-waiting" not in html and "Modellbudget" not in html
    parts = _parts(html)
    assert parts["what"].startswith(
        "Das Nutzungskontingent von Assistant ist für diesen Zeitraum aufgebraucht."
    )
    assert parts["consequence"] == "Ihre Eingaben sind erhalten."
    assert parts["todo"] == "Wenden Sie sich an Ihre Ansprechstelle."
    assert parts["id"] == "Kennung: c0ffee-77"
    en = c.get("/chat/lines", headers=as_(lang="en")).text
    assert _parts(en)["id"] == "Reference: c0ffee-77"


@pytest.mark.req("AR-15")
def test_an_answer_without_a_known_code_stays_an_answer() -> None:
    c, _, _ = client()
    assert answer(c, "Guten Tag.", "k1", code="nonsense <b>") == 200
    assert answer(c, "Noch etwas.", "k2", code="ASSIST-UNKNOWN-CODE") == 200
    html = c.get("/chat/lines", headers=as_()).text
    assert "Guten Tag." in html and "Noch etwas." in html and "pk-error" not in html


@pytest.mark.req("NF-06", "AR-15")
def test_when_the_core_is_down_the_kits_message_is_shown_and_nothing_waits() -> None:
    c, _, _ = client(core=Core(up=False))
    r = c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": "Hallo"})
    parts = _parts(r.text)
    assert parts["what"].startswith("Ein beteiligter Dienst ist gerade nicht erreichbar.")
    assert parts["todo"] == "Versuchen Sie es in einigen Minuten erneut."
    assert "data-waiting" not in r.text


@pytest.mark.req("AR-15", "AR-18")
@pytest.mark.parametrize(
    ("scope", "value"), [("installation", "*"), ("channel", "web"), ("assistant", "fido")]
)
def test_under_an_emergency_stop_nothing_goes_to_the_core_and_the_window_says_so(
    scope: str, value: str
) -> None:
    c, s, _ = client()
    s.stops.set(scope, value, by="erik")
    r = c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": "Hallo"})
    assert s.core.events == []  # type: ignore[union-attr]
    parts = _parts(r.text)
    assert parts["what"].startswith("Assistant ist durch einen Not-Aus angehalten.")
    assert parts["todo"] == "Warten Sie, bis die Verwaltung den Not-Aus aufhebt."
    assert "Gedächtnis und Erinnerungen sehen Sie weiterhin in Mein Bereich." in r.text
    assert "data-waiting" not in r.text


@pytest.mark.req("AR-15")
def test_stops_that_cannot_be_read_count_as_a_stop() -> None:
    c, s, _ = client()

    async def stored(target: object) -> bool:
        raise RuntimeError("db down")

    s.stored_stops = stored
    r = c.post("/chat", headers=fragment(), data={"csrf": TOKEN, "text": "Hallo"})
    assert s.core.events == [] and 'data-as-code="ASSIST-STOPPED"' in r.text  # type: ignore[union-attr]


@pytest.mark.req("AR-18", "SE-56")
def test_the_page_holds_the_kits_text_for_an_expired_session() -> None:
    c, _, _ = client()
    html = c.get("/chat", headers=as_()).text
    template = html.split('<template id="as-session-expired">', 1)[1].split("</template>", 1)[0]
    assert "Ihre Sitzung war abgelaufen." in template
    assert "Ihre Eingaben sind erhalten." in template
    script = (STATIC / "chat.js").read_text(encoding="utf-8")
    assert "as-session-expired" in script and "/signin" in script


@pytest.mark.req("AR-15", "NF-11")
@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize(
    "code", sorted({*states.module_codes(), *states.KIT_CODES, states.SESSION_EXPIRED})
)
def test_every_message_has_three_parts_and_no_forbidden_pattern(code: str, lang: str) -> None:
    sample = {"integration": "Firmenwiki", "topic": "Gesundheit", "n": "25"}
    values = {k: v for k, v in sample.items() if k in states.placeholders(code)}
    m = states.message(code, lang, "c0ffee-77", params=values)
    assert m.code == code and m.what and m.todo and m.correlation_id == "c0ffee-77"
    for text in (m.what, m.todo, *([m.note] if m.note else [])):
        assert find_forbidden_patterns(text, "message") == [], text
    # Exactly one next step: one sentence.
    assert len(re.findall(r"[.!?](?:\s|$)", m.todo)) == 1, m.todo


@pytest.mark.req("AR-15")
def test_a_line_keeps_code_and_reference_only() -> None:
    body = states.line_body("ASSIST-STOPPED", "c0ffee-77")
    assert body == "ASSIST-STOPPED c0ffee-77"
    assert states.parse_line(body) == ("ASSIST-STOPPED", "c0ffee-77", {})
    assert states.parse_line("Hallo Welt") is None
    with pytest.raises(states.StatesError):
        states.line_body("ASSIST-NO-SUCH", "c")


CHECKLIST = ROOT / "tests" / "acceptance" / "messages_checklist.yaml"
CASE_KEYS = {"case", "title", "status", "code"}


def check_checklist(data: Any) -> dict[int, dict[str, Any]]:
    """Every case of F-ASS-06 is done with a code both catalogues know; none can be open."""
    assert isinstance(data, dict) and set(data) == {"version", "cases"} and data["version"] == 1
    cases = {c["case"]: c for c in data["cases"]}
    assert len(cases) == len(data["cases"]) and set(cases) == set(range(1, 11))
    for case in cases.values():
        assert set(case) == CASE_KEYS, case
        assert case["status"] == "done", case
        assert states.known(case["code"]), case
        if case["code"] in states.module_codes():
            for lang in states.LANGUAGES:
                assert states.has_text(case["code"], lang), (case, lang)
    return cases


@pytest.mark.req("AR-15")
def test_the_checklist_names_every_case_of_the_conversation_as_done() -> None:
    """ASS-46-A3, ASS-46-A5: all ten cases of F-ASS-06 have their own message and code."""
    cases = check_checklist(yaml.safe_load(CHECKLIST.read_text(encoding="utf-8")))
    # Ten cases, ten different messages.
    assert len({c["code"] for c in cases.values()}) == 10  # noqa: PLR2004


@pytest.mark.req("AR-15")
@pytest.mark.parametrize(
    "change",
    [
        {"status": "open", "ticket": "ASSIST-999", "reason": "later"},
        {"status": "open"},
        {"code": "ASSIST-NO-SUCH-MESSAGE"},
        {"note": "extra field"},
    ],
)
def test_a_checklist_with_an_open_or_unknown_case_fails(change: dict[str, str]) -> None:
    data = yaml.safe_load(CHECKLIST.read_text(encoding="utf-8"))
    data["cases"][2] = {**data["cases"][2], **change}
    with pytest.raises(AssertionError):
        check_checklist(data)


@pytest.mark.req("AR-18")
@pytest.mark.parametrize(
    ("path", "current"),
    [
        ("/chat", "/chat"),
        ("/connections/approval/{request_id}", "/connections/approval/%7Brequest_id%7D"),
        ("//elsewhere.example/x", "/"),
        ("/a\\b", "/a%5Cb"),
    ],
)
def test_the_frame_marks_any_requested_path_within_its_grammar(path: str, current: str) -> None:
    # The path comes as sent; the frame encodes it rather than failing the page.
    assert current_path(path) == current
