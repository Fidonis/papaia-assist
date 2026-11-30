"""The assistant on a stack without Flow (ASS-31-A4, ASS-14-A6).

Without the entry `flow.runs` in the platform catalog the services build no
workflow gate and take no notice of Flow (`app.services.main`,
`tests/unit/test_flow_address.py`). Here assist-api runs the way it is built
then: workflows are not offered anywhere, every other page works, and a due
reminder is delivered as on a stack with Flow (the due service is the
assistant's own, ADR 0041).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.channels.web import MemoryWebChat

from .asgi import Client
from .test_delivery_api import EVENING, Prefer, _client, _create, _due, _lines

TOKENS = {"t-adam": Caller("adam", frozenset({"assist-member", "assist-admin"}))}
ADAM = {"Authorization": "Bearer t-adam", "Accept-Language": "de"}
PAGES = (
    "/",
    "/chat",
    "/rooms",
    "/abilities",
    "/settings",
    "/transparency",
    "/help",
)


class ToolGate:
    """assist-gate as the page sees it on a stack without Flow: systems, no workflow."""

    async def tool_mine(self, person: str) -> list[dict[str, Any]]:
        del person
        return []

    async def tool_list(self, person: str) -> list[dict[str, Any]]:
        del person
        return []


def without_flow() -> tuple[Client, Installation]:
    s = Installation(chat=MemoryWebChat(), tool_gate=ToolGate())
    assert s.workflow_gate is None and not s.flow_notice_secret
    return Client(create_app(s, StaticVerifier(TOKENS))), s


@pytest.mark.req("AR-09", "SE-25")
def test_workflows_are_not_offered_and_every_other_page_works() -> None:
    c, _ = without_flow()
    for path in PAGES:
        r = c.get(path, headers=ADAM)
        assert r.status_code == 200, path
        # No error of a missing Flow on any page, and no way to the workflows.
        assert 'data-pk-tone="error"' not in r.text, path
        assert 'href="/workflows"' not in r.text, path
    abilities = c.get("/abilities", headers=ADAM).text
    assert 'id="as-workflows"' not in abilities and 'id="as-servers"' in abilities
    # The page itself is not there; a call to it finds nothing.
    assert c.get("/workflows", headers=ADAM).status_code == 404
    # Nor is the page of linked accounts on this stack without the registry.
    assert c.get("/connections", headers=ADAM).status_code == 404
    assert c.post("/workflows/urlaub/release", headers=ADAM, data={"on": "1"}).status_code == 404


@pytest.mark.req("AR-09", "FA-61")
def test_a_notice_of_flow_finds_no_way_in() -> None:
    c, s = without_flow()
    r = c.post("/hooks/flow", content=b"{}", headers={"Content-Type": "application/json"})
    assert r.status_code in (401, 404)
    assert c.get("/chat", headers=ADAM).status_code == 200
    assert s.chat is not None


@pytest.mark.req("FA-61", "FA-63")
def test_a_due_reminder_is_delivered_without_flow_within_a_minute() -> None:
    c, s, clock, _, _ = _client(Prefer(fallback_channel="none"))
    assert s.workflow_gate is None and not s.flow_notice_secret
    _create(c)
    # ASS-14-A1 on this stack: she is away when it is due and finds it when she comes.
    clock.at = EVENING
    [r] = _due(c, s, EVENING + timedelta(seconds=30))
    assert r.status_code == 200 and r.json()["code"] == "ASSIST-DUE-DELIVERED"
    assert _lines(s, "anna") == ["Erinnerung: Rechnung Y prüfen"]
    page = c.get("/chat", headers={"Authorization": "Bearer t-anna", "Accept-Language": "de"})
    assert "Rechnung Y prüfen" in page.text and "data-as-unread" in page.text
