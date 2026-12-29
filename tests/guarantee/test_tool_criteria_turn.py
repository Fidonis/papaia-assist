"""Tool and model criteria in a conversation turn (ASS-29-A5, ASS-36-A3, ASS-36-A5).

One test per acceptance criterion, named in its docstring. The turn runs with
the real gate rules and output check; the script model, the gate service and
the model gateway are stand-ins.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any

import httpx
import pytest
from api.asgi import Client
from standins.routes import Routes
from unit.test_core_worker import ANNA, BOT, Reader, Sender, Workspace, ev
from unit.test_core_worker import Planner as CoreWorkerPlanner

from app.core.platform_tools import PlatformTool
from app.core.turn_gate import LocalGate, Platform
from app.errors import message
from app.models.capability import RECHECK_S, CapabilityCheck
from app.models.client import ModelClient
from app.models.gateway import CHAT, STRUCTURED
from app.ops.metrics import Metrics
from app.services.core_worker import AssistantConfig, Runtime, Worker
from app.services.main import core_app

from .test_platform_tools_turn import SEARCH, Servers, ask, run, with_tools
from .test_turn import DM, GROUP, event, texts

# A released tool the person's assistant knows, while her grant at the gate is missing.
UNGRANTED = replace(SEARCH, grant_missing=True)


@pytest.mark.req("SE-03", "SE-02")
def test_ass_29_a5_without_a_grant_no_call_and_a_card_to_grant_it() -> None:
    """ASS-29-A5: anna gave no grant; a question that needs a tool calls nothing, shows the card."""
    servers = Servers()
    planner = ask()
    c = with_tools(UNGRANTED, disclosed=frozenset({DM}))
    r, _, journal, records = run(event("Wie viel Urlaub habe ich?"), c, planner, servers, UNGRANTED)
    assert servers.calls == [] and records == []
    assert ("turn.refused", {"code": "ASSIST-GRANT-MISSING"}) in journal
    # The planner hears that the grant is missing, so it can say why nothing was read.
    [tool_msg] = [m for m in planner.seen[1] if m["role"] == "tool"]
    assert json.loads(tool_msg["content"])["code"] == "ASSIST-GRANT-MISSING"
    # After the answer: the card that leads to the grant, once.
    shown = texts(r, DM)
    assert shown[-1] == message("ASSIST-GRANT-TOOLS", "de")
    assert shown.count(message("ASSIST-GRANT-TOOLS", "de")) == 1
    assert "„Vollmacht für Assistant“" in shown[-1] and "kreuzen Sie" in shown[-1]
    # A registry grant that ended is renewed where it was given (ADR 0039).
    assert "Verbindungen" in shown[-1]


@pytest.mark.req("SE-03", "SE-10")
def test_ass_29_a5_in_a_group_room_the_card_goes_to_the_direct_room_only() -> None:
    """ASS-29-A5 in a group room: the room hears nothing of the grant; the card waits in DM."""
    servers = Servers()
    c = with_tools(UNGRANTED, disclosed=frozenset({DM, GROUP}))
    r, *_ = run(event("Vera, wie viel Urlaub habe ich?", room=GROUP), c, ask(), servers, UNGRANTED)
    assert servers.calls == []
    assert message("ASSIST-GRANT-TOOLS", "de") not in texts(r, GROUP)
    assert texts(r, DM)[-1] == message("ASSIST-GRANT-TOOLS", "de")


@pytest.mark.req("SE-03")
def test_a_granted_tool_shows_no_card() -> None:
    servers = Servers()
    c = with_tools(SEARCH, disclosed=frozenset({DM}))
    r, *_ = run(event("Wie viel Urlaub habe ich?"), c, ask(), servers, SEARCH)
    assert servers.calls and message("ASSIST-GRANT-TOOLS", "de") not in texts(r, DM)
    assert PlatformTool.from_json(SEARCH.to_json()).grant_missing is False


class Route:
    """A model route of the gateway; the model behind the alias can be swapped."""

    def __init__(self, *, tools: bool = True) -> None:
        self.tools = tools
        self.models: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.models.append(body["model"])
        if "tools" in body and not self.tools:
            # The model behind the route answers without calling the function.
            return httpx.Response(200, json={"choices": [{"message": {"content": "Gern."}}]})
        if "tools" in body:
            call = {
                "id": "c1",
                "type": "function",
                "function": {"name": "probe", "arguments": "{}"},
            }
            return httpx.Response(
                200, json={"choices": [{"message": {"content": None, "tool_calls": [call]}}]}
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}]})


def _check(route: Route, now: list[float]) -> CapabilityCheck:
    http = httpx.AsyncClient(transport=httpx.MockTransport(route), base_url="http://gateway")
    return CapabilityCheck(
        ModelClient(http, key="test-module-key", routes=Routes().route), clock=lambda: now[0]
    )


class Inbox:
    """The worker's store of events, empty but for what the test puts in."""

    def __init__(self, *events: dict[str, Any]) -> None:
        self.rows = {(e["source"], e["id"]): e for e in events}

    async def put(self, event: dict[str, Any]) -> bool:
        self.rows[(event["source"], event["id"])] = event
        return True

    async def pending(self) -> list[dict[str, Any]]:
        return list(self.rows.values())

    async def backlog(self) -> int:
        return len(self.rows)

    async def done(self, source: str, event_id: str) -> None:
        self.rows.pop((source, event_id), None)


@pytest.mark.req("AR-14", "NF-10")
def test_ass_36_a3_an_unfit_route_is_shown_to_the_administration_and_persons_get_a_notice() -> None:
    """ASS-36-A3: a route without function calls: status "Modell ungeeignet: tools", notice.

    One capability check serves both, as `app.services.main` wires it: the
    status page of assist-core and the runtime that builds each turn.
    """
    route, now = Route(tools=False), [0.0]
    check = _check(route, now)
    cfg = AssistantConfig(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        own_id=BOT,
        roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"})},
    )
    journal: list[Any] = []

    async def free(action: str) -> frozenset[str]:
        return frozenset()

    planner = CoreWorkerPlanner()
    runtime = Runtime(
        cfg,
        planner,
        Reader(),
        Workspace(),
        lambda k, f: journal.append((k, f)),
        stops=free,
        routes=Routes(),
        capability=check,
    )
    sender = Sender()
    inbox = Inbox(ev("Was steht heute an?"))
    worker = Worker(inbox, runtime.turn, sender, lambda k, f: None, silenced=runtime.silenced)
    asyncio.run(worker.drain())
    # A fixed notice instead of an answer without tools; the model is not asked.
    # (After the one-time disclosure of the room.)
    [(_, said, _)] = sender.sent
    assert said.endswith("\n\n" + message("ASSIST-MODEL-UNFIT", "de"))
    assert planner.calls == 0
    assert ("turn.model_unfit", {}) in journal
    # The operator's status page reads the same check.
    token = "t" * 32
    app = core_app(
        inbox,
        secrets={"s": "whsec_eA=="},
        metrics=Metrics(),
        metrics_token=token,
        capability=check,
    )
    status = Client(app).get("/status/model", headers={"Authorization": f"Bearer {token}"})
    body = status.json()
    assert body["state"] == "Modell ungeeignet: tools" and body["code"] == "ASSIST-MODEL-UNFIT"
    # The route is fixed: after the next check the same runtime answers again.
    route.tools = True
    now[0] = RECHECK_S + 1
    asyncio.run(inbox.put(ev("Was steht heute an?", mid="$2")))
    asyncio.run(worker.drain())
    assert planner.calls > 0 and "Teamrunde" in sender.sent[-1][1]


@pytest.mark.req("AR-14", "NF-10")
def test_ass_36_a5_a_model_swapped_behind_the_route_needs_no_change_of_the_assistant() -> None:
    """ASS-36-A5: the route moves to another model; only the alias is ever named."""
    route, now = Route(tools=True), [0.0]
    check = _check(route, now)
    assert asyncio.run(check.current()).state == "fit"
    # The operator swaps the model behind the alias for one without function calls.
    route.tools = False
    now[0] = RECHECK_S + 1
    assert asyncio.run(check.current()).state == "unfit"
    # And back: seen again at the next check, nothing in the assistant changed.
    route.tools = True
    now[0] = 2 * RECHECK_S + 2
    assert asyncio.run(check.current()).state == "fit"
    assert set(route.models) == {CHAT, STRUCTURED}


@pytest.mark.req("SE-03", "FA-11")
def test_the_planner_reads_at_the_tool_that_the_delegation_is_missing() -> None:
    """Without the note a model says it has no such function, and no card comes."""
    c = with_tools(UNGRANTED)
    gate = LocalGate(c, Workspace(), platform=Platform((UNGRANTED,), Servers()))
    offered = gate.tools_offered()[-1]["function"]
    assert offered["name"] == "wiki__search_pages"
    assert offered["description"].startswith(SEARCH.description)
    assert "delegation for it is missing" in offered["description"]


@pytest.mark.req("AR-05", "FA-11")
@pytest.mark.parametrize(
    ("code", "sentence"),
    [
        ("ASSIST-TOOLS-UNREACHABLE", "ASSIST-INTEGRATION-STOPPED"),
        ("ASSIST-TOOLS-PROTOCOL", None),
    ],
)
def test_a_tool_whose_server_is_away_is_not_called_and_the_person_reads_why(
    code: str, sentence: str | None
) -> None:
    away = replace(
        SEARCH, unavailable=code, titles={"de": "Seiten suchen"}, server_titles={"de": "Wiki"}
    )
    c = with_tools(away, disclosed=frozenset({DM}))
    gate = LocalGate(c, Workspace(), platform=Platform((away,), Servers()))
    assert "cannot be used at the moment" in gate.tools_offered()[-1]["function"]["description"]
    servers, planner = Servers(), ask()
    r, _, journal, records = run(event("Wie viel Urlaub habe ich?"), c, planner, servers, away)
    assert servers.calls == [] and records == []
    assert ("turn.refused", {"code": code}) in journal
    [tool_msg] = [m for m in planner.seen[1] if m["role"] == "tool"]
    assert json.loads(tool_msg["content"])["code"] == code
    if sentence is not None:
        shown = [o for o in r.outgoing if o.room == DM]
        assert shown[-1].code == sentence and shown[-1].params == {"integration": "Wiki"}
