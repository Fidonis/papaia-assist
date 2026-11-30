"""Pages "Abilities" and "Tool servers" (ADR 0032).

The pages ask assist-gate, which asks each server with the signed-in person's
own token; checked against a stand-in of the gate.
"""

from __future__ import annotations

from typing import Any

import pytest
from standins.connect import StandInPersonRegistry

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.core.platform_tools import ToolError

from .asgi import Client

TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"}), "Anna Beispiel"),
    "t-admin": Caller("adam", frozenset({"assist-member", "assist-admin"})),
}


def tool(name: str, **over: Any) -> dict[str, Any]:
    base = {
        "tool": name,
        "title": name,
        "description": f"Beschreibung von {name} <i>",
        "scope": "",
        "changed": False,
        "offerable": True,
        "reads_hint": True,
        "requests": [],
        "granted": [],
    }
    return {**base, **over}


class StandInGate:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.fail = ""
        self.servers: list[dict[str, Any]] = [
            {
                "server": "wiki",
                "title": "Wiki",
                "data_class": "internal",
                "error": "",
                "tools": [
                    tool("search_pages", scope="all"),
                    tool("edit_page", reads_hint=False),
                    tool("odd tool", offerable=False),
                ],
            },
            {
                "server": "erp",
                "title": "Warenwirtschaft",
                "data_class": "confidential",
                "error": "",
                "tools": [
                    tool(
                        "stock",
                        scope="persons",
                        requests=[{"person": "anna", "name": "Anna Beispiel"}],
                        granted=[{"person": "ben", "name": "Ben"}],
                    ),
                    tool("prices", changed=True),
                ],
            },
            {
                "server": "docs",
                "title": "Dokumente",
                "data_class": "internal",
                "error": "ASSIST-TOOLS-UNREACHABLE",
                "tools": [],
            },
        ]
        self.mine: list[dict[str, Any]] = [
            {
                "server": "wiki",
                "title": "Wiki",
                "off": False,
                "error": "",
                "tools": [
                    {
                        "tool": "search_pages",
                        "title": "Seiten suchen",
                        "description": "Sucht im Wiki.",
                        "state": "on",
                    }
                ],
            },
            {
                "server": "erp",
                "title": "Warenwirtschaft",
                "off": False,
                "error": "",
                "tools": [
                    {
                        "tool": "stock",
                        "title": "Bestand",
                        "description": "Bestand.",
                        "state": "request",
                    }
                ],
            },
        ]

    def _check(self) -> None:
        if self.fail:
            raise ToolError(self.fail)

    async def tool_list(self, person: str) -> list[dict[str, Any]]:
        self._check()
        return self.servers

    async def tool_mine(self, person: str) -> list[dict[str, Any]]:
        self._check()
        return self.mine

    async def tool_release(
        self, person: str, server: str, tool: str, *, scope: str, reads_only: bool
    ) -> None:
        self._check()
        self.calls.append(("release", person, server, tool, scope, reads_only))

    async def tool_settle(
        self, person: str, server: str, tool: str, for_person: str, *, grant: bool
    ) -> None:
        self.calls.append(("settle", person, server, tool, for_person, grant))

    async def tool_forget(self, admin: str, person: str) -> None:
        self.calls.append(("forget", admin, person))

    async def tool_request(self, person: str, name: str, server: str, tool: str) -> None:
        self.calls.append(("request", person, name, server, tool))

    async def tool_switch(self, person: str, server: str, *, on: bool) -> None:
        self.calls.append(("switch", person, server, on))

    async def flow_mine(self, person: str) -> list[dict[str, Any]]:
        return [{"title": "Bestellung anlegen", "examples": ["neue Bestellung <b>"]}]


def client(*, tools: bool = True, flow: bool = False) -> tuple[Client, StandInGate]:
    g = StandInGate()
    s = Installation(
        tool_gate=g if tools else None,
        workflow_gate=g if flow else None,
        # Mail and calendar are offered only with the platform's registry.
        connections=StandInPersonRegistry(),
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), g


def as_(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Cookie": "assist_csrf=c1", "Accept-Language": "de"}


@pytest.mark.req("FA-77", "AR-18")
def test_the_person_sees_what_the_assistant_can_do_for_them() -> None:
    c, _ = client(flow=True)
    r = c.get("/abilities", headers=as_("t-anna"))
    assert r.status_code == 200
    html = r.text
    assert "Fähigkeiten" in html and 'href="/abilities"' in html.split("</aside>")[0]
    # Mail and calendar lead to the connections; workflows show what to say.
    assert 'href="/connections"' in html
    assert "Bestellung anlegen" in html and "neue Bestellung &lt;b&gt;" in html
    assert "Seiten suchen" in html and "Sucht im Wiki." in html
    # A tool released on request can be asked for.
    assert 'action="/abilities/erp/stock/request"' in html and "Anfragen" in html
    assert 'action="/abilities/wiki/switch"' in html


@pytest.mark.req("FA-77", "AR-18")
def test_without_tool_servers_and_flow_the_page_still_says_what_is_there() -> None:
    c, _ = client(tools=False)
    r = c.get("/abilities", headers=as_("t-anna"))
    assert r.status_code == 200 and 'href="/connections"' in r.text
    assert "Werkzeugserver" not in r.text.split("</aside>")[1]


@pytest.mark.req("FA-77", "SE-56")
def test_the_person_switches_a_server_and_asks_for_a_tool_with_the_form_token() -> None:
    c, g = client()
    bad = c.post("/abilities/wiki/switch", headers=as_("t-anna"), data={"csrf": "x", "on": "0"})
    assert bad.status_code == 403 and g.calls == []
    ok = c.post("/abilities/wiki/switch", headers=as_("t-anna"), data={"csrf": "c1", "on": "0"})
    assert ok.status_code == 303 and ok.headers["location"] == "/abilities"
    c.post("/abilities/erp/stock/request", headers=as_("t-anna"), data={"csrf": "c1"})
    # The name comes from the sign-in, never from the form.
    c.post(
        "/abilities/erp/stock/request",
        headers=as_("t-anna"),
        data={"csrf": "c1", "name": "Erik Admin"},
    )
    assert g.calls == [
        ("switch", "anna", "wiki", False),
        ("request", "anna", "Anna Beispiel", "erp", "stock"),
        ("request", "anna", "Anna Beispiel", "erp", "stock"),
    ]


@pytest.mark.req("SE-21", "AR-18")
def test_the_administration_sees_each_server_with_each_tool_and_its_state() -> None:
    c, _ = client()
    r = c.get("/toolservers", headers=as_("t-admin"))
    assert r.status_code == 200
    html = r.text
    assert 'href="/toolservers"' in html.split("</aside>")[0]
    assert "Warenwirtschaft" in html and "vertraulich" in html
    assert "Beschreibung von stock &lt;i&gt;" in html and "<i>" not in html.split("</aside>")[1]
    assert "Für alle freigegeben" in html and "Auf Anfrage freigegeben" in html
    assert "geändert" in html  # prices changed since its release
    assert "kann nicht angeboten werden" in html
    # The server does not call edit_page a reading tool: the page says so.
    assert "Der Server bezeichnet dieses Werkzeug nicht als nur lesend." in html
    assert "Anna Beispiel" in html and 'action="/toolservers/erp/stock/persons/anna"' in html
    assert "Der Werkzeugserver antwortet gerade nicht." in html  # docs


@pytest.mark.req("SE-21", "SE-56")
def test_only_the_administration_releases_and_only_with_the_form_token() -> None:
    c, g = client()
    assert c.get("/toolservers", headers=as_("t-anna")).status_code == 403
    assert 'href="/toolservers"' not in c.get("/settings", headers=as_("t-anna")).text
    data = {"csrf": "c1", "scope": "all", "reads_only": "1"}
    no = c.post("/toolservers/wiki/search_pages/release", headers=as_("t-anna"), data=data)
    assert no.status_code == 403
    bad = c.post(
        "/toolservers/wiki/search_pages/release", headers=as_("t-admin"), data={**data, "csrf": "x"}
    )
    assert bad.status_code == 403 and g.calls == []
    ok = c.post("/toolservers/wiki/search_pages/release", headers=as_("t-admin"), data=data)
    assert ok.status_code == 303 and ok.headers["location"] == "/toolservers"
    # Without the confirmation that the tool only reads, the gate is told so.
    c.post(
        "/toolservers/wiki/edit_page/release",
        headers=as_("t-admin"),
        data={"csrf": "c1", "scope": "persons"},
    )
    c.post(
        "/toolservers/wiki/search_pages/release",
        headers=as_("t-admin"),
        data={"csrf": "c1", "scope": ""},
    )
    c.post(
        "/toolservers/erp/stock/persons/anna",
        headers=as_("t-admin"),
        data={"csrf": "c1", "grant": "1"},
    )
    c.post(
        "/toolservers/erp/stock/persons/ben",
        headers=as_("t-admin"),
        data={"csrf": "c1", "grant": "0"},
    )
    assert g.calls == [
        ("release", "adam", "wiki", "search_pages", "all", True),
        ("release", "adam", "wiki", "edit_page", "persons", False),
        ("release", "adam", "wiki", "search_pages", "", False),
        ("settle", "adam", "erp", "stock", "anna", True),
        ("settle", "adam", "erp", "stock", "ben", False),
    ]


@pytest.mark.req("AR-09")
def test_a_refused_release_is_explained_on_the_page() -> None:
    c, g = client()
    g.fail = "ASSIST-TOOLS-WRITE"
    r = c.post(
        "/toolservers/wiki/edit_page/release",
        headers=as_("t-admin"),
        data={"csrf": "c1", "scope": "all"},
    )
    assert r.status_code == 303 and r.headers["location"] == "/toolservers?error=ASSIST-TOOLS-WRITE"
    g.fail = ""
    page = c.get("/toolservers?error=ASSIST-TOOLS-WRITE", headers=as_("t-admin")).text
    assert "Eine lesende Funktion wird nur freigegeben" in page
    # Only a code of the catalogue is shown, never text from the address.
    odd = c.get("/toolservers?error=<script>", headers=as_("t-admin")).text
    assert "<script>" not in odd.split("</aside>")[1]


@pytest.mark.req("AR-18")
def test_without_tool_servers_there_is_no_administration_page() -> None:
    c, _ = client(tools=False)
    assert c.get("/toolservers", headers=as_("t-admin")).status_code == 404
    assert 'href="/toolservers"' not in c.get("/settings", headers=as_("t-admin")).text


@pytest.mark.req("AR-18", "SE-56")
def test_every_page_offers_the_sign_out() -> None:
    c, _ = client()
    nav = c.get("/abilities", headers=as_("t-anna")).text.split("</aside>")[0]
    assert '<form method="post" action="/auth/logout">' in nav and "Abmelden" in nav


@pytest.mark.req("SE-03", "FA-77")
@pytest.mark.sector("E-14", "N-22")
def test_the_administration_removes_a_person_who_left_and_nobody_else_can() -> None:
    c, g = client()
    g.servers[1]["tools"][0].update(
        scope="persons", granted=[{"person": "p-17", "name": "Anna Beispiel"}], requests=[]
    )
    page = c.get("/toolservers", headers=as_("t-admin")).text
    # The person is chosen by name; the page says what goes and what stays.
    assert 'action="/toolservers/persons/forget"' in page
    assert '<option value="p-17">Anna Beispiel</option>' in page
    assert "Ausgeschieden" in page
    data = {"csrf": "c1", "person": "p-17"}
    assert (
        c.post("/toolservers/persons/forget", headers=as_("t-anna"), data=data).status_code == 403
    )
    bad = c.post("/toolservers/persons/forget", headers=as_("t-admin"), data={**data, "csrf": "x"})
    assert bad.status_code == 403 and g.calls == []
    ok = c.post("/toolservers/persons/forget", headers=as_("t-admin"), data=data)
    assert ok.status_code == 303 and g.calls == [("forget", "adam", "p-17")]
    # Without a person chosen nothing is asked of the gate.
    c.post("/toolservers/persons/forget", headers=as_("t-admin"), data={"csrf": "c1"})
    assert len(g.calls) == 1


@pytest.mark.req("SE-21", "SE-56", "FA-77")
def test_the_administration_names_a_person_for_a_tool_released_for_named_persons() -> None:
    c, g = client()
    page = c.get("/toolservers", headers=as_("t-admin")).text
    assert 'action="/toolservers/erp/stock/persons"' in page and "Personenkennung" in page
    data = {"csrf": "c1", "person": "p-42"}
    assert (
        c.post("/toolservers/erp/stock/persons", headers=as_("t-anna"), data=data).status_code
        == 403
    )
    ok = c.post("/toolservers/erp/stock/persons", headers=as_("t-admin"), data=data)
    assert ok.status_code == 303 and g.calls == [("settle", "adam", "erp", "stock", "p-42", True)]
    # Not a person id: refused on the page, the gate is not asked.
    bad = c.post(
        "/toolservers/erp/stock/persons", headers=as_("t-admin"), data={**data, "person": "a b"}
    )
    assert (
        bad.headers["location"] == "/toolservers?error=ASSIST-TOOLS-UNKNOWN" and len(g.calls) == 1
    )


@pytest.mark.req("AR-18", "AR-09")
def test_titles_and_effects_come_from_the_catalog_in_the_language_of_the_page() -> None:
    c, g = client()
    g.servers[0]["titles"] = {"de": "Wiki der Firma", "en": "Company wiki"}
    g.servers[0]["tools"][1].update(effect="write", titles={"de": "Seite ändern", "en": "Edit"})
    html = c.get("/toolservers", headers=as_("t-admin")).text
    assert "Wiki der Firma" in html and "Seite ändern" in html
    # A writing tool is released one by one, without the reading checkbox (ADR 0055).
    assert "Ändert etwas im Zielsystem" in html and ">Mit Bestätigung freigeben<" in html
    edit = html[html.index("Seite ändern") : html.index("Mit Bestätigung freigeben")]
    assert 'name="reads_only"' not in edit
    r = c.post(
        "/toolservers/wiki/edit_page/release",
        headers=as_("t-admin"),
        data={"csrf": "c1", "scope": "persons"},
    )
    assert r.status_code == 303 and g.calls[-1] == (
        "release",
        "adam",
        "wiki",
        "edit_page",
        "persons",
        False,
    )
    english = c.get("/toolservers", headers={**as_("t-admin"), "Accept-Language": "en"}).text
    assert "Company wiki" in english
