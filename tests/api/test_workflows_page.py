"""Page "Workflows": the organisation releases workflows of Flow for the assistant (ADR 0029).

The page asks assist-gate, which asks Flow with the administrator's own
token; checked against a stand-in of the gate.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.core.workflow_start import WorkflowError

from .asgi import Client

TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"})),
    "t-admin": Caller("adam", frozenset({"assist-member", "assist-admin"})),
}


class StandInGate:
    def __init__(self) -> None:
        self.rows = [
            {
                "workflow": "bestellung-anlegen",
                "title": "Bestellung anlegen",
                "released": False,
                "changed": False,
                "offerable": True,
            },
            {
                "workflow": "urlaub",
                "title": "Urlaub",
                "released": True,
                "changed": False,
                "offerable": True,
            },
            {
                "workflow": "inventur",
                "title": "Inventur",
                "released": False,
                "changed": True,
                "offerable": True,
            },
            {
                "workflow": "bericht",
                "title": "Bericht <b>",
                "released": False,
                "changed": False,
                "offerable": False,
            },
        ]
        self.released: list[tuple[str, str, bool]] = []
        self.fail = ""

    async def flow_list(self, person: str) -> list[dict[str, Any]]:
        if self.fail:
            raise WorkflowError(self.fail)
        return list(self.rows)

    async def flow_release(self, person: str, workflow: str, *, on: bool) -> None:
        if self.fail:
            raise WorkflowError(self.fail)
        self.released.append((person, workflow, on))


def client(*, gate: bool = True) -> tuple[Client, StandInGate]:
    g = StandInGate()
    s = Installation(workflow_gate=g if gate else None)
    return Client(create_app(s, StaticVerifier(TOKENS))), g


def as_(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Cookie": "assist_csrf=c1", "Accept-Language": "de"}


@pytest.mark.req("SE-21", "AR-18")
def test_the_administration_sees_each_workflow_with_its_state() -> None:
    c, _ = client()
    r = c.get("/workflows", headers=as_("t-admin"))
    assert r.status_code == 200
    html = r.text
    assert "Bestellung anlegen" in html and "Freigeben" in html
    assert "Zurückziehen" in html  # the released one
    assert "geändert" in html  # changed since its release
    assert "kann nicht angeboten werden" in html  # no flat input
    assert "Bericht &lt;b&gt;" in html and "Bericht <b>" not in html
    assert 'href="/workflows"' in html.split("</aside>")[0]


@pytest.mark.req("SE-21", "SE-56")
def test_only_the_administration_releases_and_only_with_the_form_token() -> None:
    c, g = client()
    assert c.get("/workflows", headers=as_("t-anna")).status_code == 403
    assert 'href="/workflows"' not in c.get("/settings", headers=as_("t-anna")).text
    data = {"csrf": "c1", "on": "1"}
    assert c.post("/workflows/urlaub/release", headers=as_("t-anna"), data=data).status_code == 403
    bad = c.post("/workflows/urlaub/release", headers=as_("t-admin"), data={"csrf": "x", "on": "1"})
    assert bad.status_code == 403 and g.released == []
    ok = c.post("/workflows/bestellung-anlegen/release", headers=as_("t-admin"), data=data)
    assert ok.status_code == 303 and ok.headers["location"] == "/workflows"
    off = {"csrf": "c1", "on": "0"}
    c.post("/workflows/urlaub/release", headers=as_("t-admin"), data=off)
    assert g.released == [("adam", "bestellung-anlegen", True), ("adam", "urlaub", False)]


@pytest.mark.req("FA-11")
def test_flow_out_of_reach_is_said_on_the_page() -> None:
    c, g = client()
    g.fail = "ASSIST-WORKFLOW-UNREACHABLE"
    r = c.get("/workflows", headers=as_("t-admin"))
    assert r.status_code == 503 and "Flow antwortet gerade nicht" in r.text


@pytest.mark.req("AR-18")
def test_without_flow_there_is_no_page() -> None:
    c, _ = client(gate=False)
    assert c.get("/workflows", headers=as_("t-admin")).status_code == 404
    assert 'href="/workflows"' not in c.get("/settings", headers=as_("t-admin")).text
