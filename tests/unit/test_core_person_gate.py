"""Tools of each turn come from the gate for the event's person (ASS-28, ADR 0060).

assist-core holds one signed link to assist-gate. The port of a turn names the
person of the signed event, so the gate decides for that person on every call:
two consecutive turns of different persons see different tools, and what one
person switched off never reaches another's turn or comes back for her.
Checked against the gate's own routes with stand-ins of the identity provider
and the tool servers, not on a live system.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx
import pytest
from standins.routes import Routes
from unit.test_core_persons import BASE, WEB, web_event
from unit.test_core_worker import Inbox, Reader, Sender, Workspace
from unit.test_gate_tools import CORE, Rig, run

from app.core.platform_tools import ALL
from app.core.turn import PlannerStep
from app.services import main
from app.services.core_worker import AssistantConfig, PersonRuntimes, Runtime, Worker

GATE_URL = "http://assist-gate:8080"


class ToolPlanner:
    """Notes the platform tools each step is offered and answers without a call."""

    def __init__(self) -> None:
        self.offered: list[list[str]] = []

    async def plan(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> PlannerStep:
        names = sorted(str(t.get("function", {}).get("name", "")) for t in tools)
        self.offered.append([n for n in names if "__" in n])
        return PlannerStep("Erledigt.", ())


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Rig:
    """The gate with the wiki released for everyone; anna switched it off for herself."""
    r = Rig()
    run(r.api.tool_release("erik", "wiki", "search_pages", scope=ALL, reads_only=True))
    run(r.api.tool_switch("anna", "wiki", on=False))
    for name in ("ASSIST_FLOW_URL", "ASSIST_PLATFORM_CATALOG", "ASSIST_DB_DSN"):
        monkeypatch.delenv(name, raising=False)
    # Exactly what the add-on gives assist-core: the gate's address and its secret.
    monkeypatch.setenv("ASSIST_GATE_URL", GATE_URL)
    monkeypatch.setenv("ASSIST_GATE_CORE_SECRET", CORE)

    def internal(url: str, timeout: float) -> httpx.AsyncClient:
        assert url == GATE_URL
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=r.app), base_url=url, timeout=timeout
        )

    monkeypatch.setattr(main, "internal", internal)
    return r


def worker_of(inbox: Inbox, planner: ToolPlanner) -> tuple[Worker, list[AssistantConfig]]:
    gate = main.person_gate(os.environ)
    assert gate is not None
    built: list[AssistantConfig] = []

    async def no_stops(action: str) -> frozenset[str]:
        return frozenset()

    def build(cfg: AssistantConfig) -> Runtime:
        built.append(cfg)
        workflows, platform = gate.for_person(cfg.person, cfg.assistant)
        return Runtime(
            cfg,
            planner,
            Reader(),
            Workspace(),
            lambda k, f: None,
            stops=no_stops,
            routes=Routes(),
            workflows=workflows,
            platform=platform,
            source_check=platform,
        )

    persons = PersonRuntimes(BASE, build, lambda k, f: None, sources=frozenset({WEB}))
    return Worker(inbox, None, Sender(), lambda k, f: None, persons=persons), built


@pytest.mark.req("SE-21", "AR-02")
def test_two_consecutive_turns_of_different_persons_get_different_tools(rig: Rig) -> None:
    planner = ToolPlanner()
    w, built = worker_of(Inbox(web_event("anna", mid="a1"), web_event("ben", mid="b1")), planner)
    asyncio.run(w.drain())
    assert [c.person for c in built] == ["anna", "ben"]
    assert planner.offered == [[], ["wiki__search_pages"]]


@pytest.mark.req("SE-21", "AR-02")
def test_a_later_turn_asks_the_gate_again_for_the_same_person(rig: Rig) -> None:
    # ben's runtime is kept between turns; his tools are not: the next turn
    # asks the gate again and sees that he switched the wiki off meanwhile.
    planner = ToolPlanner()
    inbox = Inbox(web_event("ben", mid="b1"))
    w, built = worker_of(inbox, planner)
    asyncio.run(w.drain())
    run(rig.api.tool_switch("ben", "wiki", on=False))
    asyncio.run(w.process(web_event("ben", mid="b2")))
    assert [c.person for c in built] == ["ben"]
    assert planner.offered == [["wiki__search_pages"], []]


@pytest.mark.req("SE-21")
def test_without_the_gate_no_person_gets_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASSIST_GATE_URL", raising=False)
    assert main.person_gate(os.environ) is None


@pytest.mark.req("SE-21")
def test_the_gate_needs_the_core_secret_and_a_person(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASSIST_GATE_URL", GATE_URL)
    monkeypatch.delenv("ASSIST_GATE_CORE_SECRET", raising=False)
    with pytest.raises(SystemExit, match="ASSIST_GATE_CORE_SECRET"):
        main.person_gate(os.environ)
    monkeypatch.setenv("ASSIST_GATE_CORE_SECRET", CORE)
    gate = main.person_gate(os.environ)
    assert gate is not None
    for person in ("", "an na", "x" * 256):
        with pytest.raises(ValueError, match="person"):
            gate.for_person(person, "fido")
