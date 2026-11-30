"""assist-gate towards papaia Flow: list, release and start (ADR 0029, ADR 0059).

Checked against stand-ins of the identity provider and of Flow, not on a
live system.
"""

from __future__ import annotations

import asyncio
import base64
import os
from typing import Any

import httpx
import jwt
import pytest
from fastapi import FastAPI
from standins.flow import StandInFlow
from standins.keycloak import GATE, ISSUER, StandInKeycloak

from app.auth.registry_grant import (
    GateExchange,
    GrantMissingError,
    MemoryGrantStore,
    RegistryGrants,
)
from app.auth.sealed import SealedStore
from app.core.workflow_start import Draft, WorkflowError, pin_of
from app.services.gate_flow import FlowLink, GateWorkflows, MemoryDrafts, MemoryReleases, NoFlow
from app.services.gate_link import GateClient, add_gate_routes

ORDER: dict[str, Any] = {
    "workflow": "bestellung-anlegen",
    "title": "Bestellung anlegen",
    "description": "",
    "examples": ["neue Bestellung"],
    "digest": "sha256:d1",
    "input_schema": {
        "type": "object",
        "required": ["menge"],
        "properties": {"menge": {"type": "integer", "minimum": 1}},
    },
}
LEAVE: dict[str, Any] = {
    "workflow": "urlaub",
    "title": "Urlaub",
    "description": "",
    "input_schema": {"type": "object", "properties": {}},
}


def secret() -> str:
    return "whsec_" + base64.b64encode(os.urandom(32)).decode()


CORE, API = secret(), secret()


class Rig:
    def __init__(self, *entries: dict[str, Any]) -> None:
        self.kc, self.flow = StandInKeycloak(), StandInFlow(*entries)
        self.grants = RegistryGrants(
            MemoryGrantStore(),
            SealedStore.with_new_master_key(),
            GateExchange(self.kc.client(), ISSUER, *GATE),
        )
        self.releases = MemoryReleases()
        self.link = FlowLink(self.flow.client(), self.grants, self.releases)
        app = FastAPI()
        add_gate_routes(app, self.grants, {"assist-core": CORE, "assist-api": API}, flow=self.link)
        self.app = app
        self.core, self.api = self.client("assist-core", CORE), self.client("assist-api", API)
        for person in ("anna", "ben"):
            run(self.api.grant(person, self.kc.code_for(person), "v", "http://a/cb"))

    def client(self, caller: str, key: str) -> GateClient:
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://g")
        return GateClient(http, caller=caller, secret=key)

    def port(self, person: str = "anna") -> GateWorkflows:
        return GateWorkflows(self.core, person, MemoryDrafts(), assistant="vera")


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def draft(entry: dict[str, Any], **values: Any) -> Draft:
    return Draft(workflow=entry["workflow"], pin=pin_of(entry), key="k1", values=values)


@pytest.mark.req("SE-03", "AR-08")
def test_the_same_grant_gives_a_token_for_flow_only_to_the_gate() -> None:
    r = Rig(ORDER)
    claims = jwt.decode(run(r.grants.token("anna", "flow")), options={"verify_signature": False})
    assert (claims["sub"], claims["aud"]) == ("anna", "flow")
    # The registry token is a different one; neither is cached for the other.
    registry = jwt.decode(run(r.grants.token("anna")), options={"verify_signature": False})
    assert registry["aud"] == "papaia-connect"
    with pytest.raises(GrantMissingError):
        run(r.grants.token("anna", "somewhere-else"))


@pytest.mark.req("SE-21", "FA-61")
def test_nothing_is_offered_until_the_organisation_releases_it() -> None:
    r = Rig(ORDER, LEAVE)
    assert run(r.port().offered()) == []
    listed = run(r.api.flow_list("anna"))
    assert [(w["workflow"], w["released"], w["offerable"]) for w in listed] == [
        ("bestellung-anlegen", False, True),
        ("urlaub", False, True),
    ]
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    assert [o.workflow for o in run(r.port().offered())] == ["bestellung-anlegen"]
    assert r.releases.events == [("workflow.released", "anna", "bestellung-anlegen")]
    run(r.api.flow_release("anna", "bestellung-anlegen", on=False))
    assert run(r.port().offered()) == []


@pytest.mark.req("SE-04", "FA-61")
def test_the_list_follows_the_persons_rights_in_flow() -> None:
    r = Rig(ORDER)
    r.flow.runners["bestellung-anlegen"] = {"anna"}
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    assert [o.workflow for o in run(r.port("anna").offered())] == ["bestellung-anlegen"]
    assert run(r.port("ben").offered()) == []
    # Flow was asked with each person's own token.
    assert {s for s, _ in r.flow.calls} == {"anna", "ben"}


@pytest.mark.req("SE-22")
def test_a_changed_workflow_falls_out_until_it_is_released_again() -> None:
    r = Rig(ORDER)
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    # A new release in Flow: same name and input, another digest.
    r.flow.entries[0] = {**ORDER, "digest": "sha256:d2"}
    assert run(r.port().offered()) == []
    [w] = run(r.api.flow_list("anna"))
    assert (w["released"], w["changed"]) == (False, True)


@pytest.mark.req("FA-61", "SE-03")
@pytest.mark.sector("N-20")
def test_the_start_runs_with_the_persons_token_and_the_key() -> None:
    # ASS-31-A1: exactly one run in Flow with anna as the one who started it; its
    # number comes back for the chat window.
    r = Rig(ORDER)
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    assert run(r.port().start(draft(ORDER, menge=3))) == "1"
    assert r.flow.runs == [
        {
            "by": "anna",
            "workflow": "bestellung-anlegen",
            "input": {"menge": 3},
            "channel": "conversation",
        }
    ]
    # The same key again: Flow answers with the first run.
    assert run(r.port().start(draft(ORDER, menge=3))) == "1"
    assert len(r.flow.runs) == 1


@pytest.mark.req("SE-22", "SE-24")
def test_the_gate_refuses_what_was_not_released_or_does_not_fit() -> None:
    r = Rig(ORDER, LEAVE)
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    cases = [
        (draft(LEAVE), "ASSIST-WORKFLOW-NOT-RELEASED"),
        (draft({**ORDER, "title": "x"}, menge=1), "ASSIST-WORKFLOW-CHANGED"),
        (draft(ORDER, menge=0), "ASSIST-TOOL-ARGUMENTS"),
        (draft(ORDER, menge=1, more="x"), "ASSIST-TOOL-ARGUMENTS"),
    ]
    for d, code in cases:
        with pytest.raises(WorkflowError) as exc:
            run(r.port().start(d))
        assert exc.value.code == code
    r.flow.runners["bestellung-anlegen"] = set()
    with pytest.raises(WorkflowError) as exc:
        run(r.port().start(draft(ORDER, menge=1)))
    assert exc.value.code == "ASSIST-WORKFLOW-NOT-RELEASED"
    assert r.flow.runs == []


@pytest.mark.req("AR-08")
def test_only_the_core_starts_and_only_the_api_releases() -> None:
    r = Rig(ORDER)
    with pytest.raises(WorkflowError) as exc:
        run(r.core.flow_release("anna", "bestellung-anlegen", on=True))
    assert exc.value.code == "ASSIST-GATE-CALLER"
    with pytest.raises(WorkflowError) as exc:
        run(r.api.flow_start("anna", draft(ORDER, menge=1)))
    assert exc.value.code == "ASSIST-GATE-CALLER"


@pytest.mark.req("FA-11")
def test_flow_out_of_reach_is_told_as_such() -> None:
    r = Rig(ORDER)
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    r.flow.down = True
    with pytest.raises(WorkflowError) as exc:
        run(r.port().start(draft(ORDER, menge=1)))
    assert exc.value.code == "ASSIST-WORKFLOW-UNREACHABLE"


@pytest.mark.req("SE-03")
def test_without_a_grant_the_turn_sees_the_source_as_missing() -> None:
    from app.core.turn_gate import SourceUnavailableError  # noqa: PLC0415

    r = Rig(ORDER)
    run(r.api.revoke("anna"))
    with pytest.raises(SourceUnavailableError):
        run(r.port().offered())


@pytest.mark.req("SE-22")
def test_drafts_are_kept_per_assistant_and_room() -> None:
    drafts = MemoryDrafts()
    r = Rig(ORDER)
    a = GateWorkflows(r.core, "anna", drafts, assistant="vera")
    b = GateWorkflows(r.core, "ben", drafts, assistant="otto")
    run(a.keep("!dm", draft(ORDER)))
    assert run(a.draft("!dm")) == draft(ORDER)
    assert run(b.draft("!dm")) is None
    run(a.keep("!dm", None))
    assert run(a.draft("!dm")) is None


@pytest.mark.req("FA-73", "SE-22")
@pytest.mark.sector("E-16", "N-21", "G-22")
def test_an_emergency_stop_holds_in_the_gate_itself_before_a_start() -> None:
    r = Rig(ORDER)
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    state = {"stopped": True, "broken": False}

    async def stopped(action: str) -> bool:
        if state["broken"]:
            raise OSError("stop table out of reach")
        return state["stopped"] and action == "workflow.start"

    r.link.stopped = stopped
    with pytest.raises(WorkflowError) as held:
        run(r.port().start(draft(ORDER, menge=3)))
    assert held.value.code == "ASSIST-GATE-STOPPED" and r.flow.runs == []
    state.update(stopped=False, broken=True)
    with pytest.raises(WorkflowError) as blind:
        run(r.port().start(draft(ORDER, menge=3)))
    assert blind.value.code == "ASSIST-GATE-STOPPED" and r.flow.runs == []
    state["broken"] = False
    assert run(r.port().start(draft(ORDER, menge=3))) == "1"


@pytest.mark.req("SE-21", "SE-22", "FA-61")
def test_a_workflow_flow_did_not_release_for_the_conversation_cannot_be_started() -> None:
    """ASS-31: only what Flow released for a conversation is listed, released and started."""
    r = Rig(ORDER, LEAVE)
    r.flow.not_startable = {"urlaub"}
    assert [w["workflow"] for w in run(r.api.flow_list("anna"))] == ["bestellung-anlegen"]
    with pytest.raises(WorkflowError) as refused:
        run(r.api.flow_release("anna", "urlaub", on=True))
    assert refused.value.code == "ASSIST-WORKFLOW-NOT-RELEASED"
    # Released by the organisation, then withdrawn from the conversation in Flow.
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    r.flow.not_startable.add("bestellung-anlegen")
    assert run(r.port().offered()) == []
    with pytest.raises(WorkflowError) as gone:
        run(r.port().start(draft(ORDER, menge=1)))
    assert gone.value.code == "ASSIST-WORKFLOW-NOT-RELEASED"
    assert r.flow.runs == []
    # Flow was asked on its conversation channel, never on the plain list of workflows.
    assert ("anna", "/api/v1/workflows") in r.flow.calls


@pytest.mark.req("SE-22", "SE-24")
def test_a_start_flow_refuses_is_told_as_not_released_and_starts_nothing() -> None:
    """ASS-31-A2: a start Flow refuses ends with Flow's refusal, also after a listing."""
    r = Rig(ORDER)
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    r.flow.refuse = {"bestellung-anlegen"}
    with pytest.raises(WorkflowError) as exc:
        run(r.port().start(draft(ORDER, menge=1)))
    assert exc.value.code == "ASSIST-WORKFLOW-NOT-RELEASED"
    assert r.flow.runs == []


@pytest.mark.req("SE-22", "FA-61")
def test_example_phrases_come_from_the_chat_trigger_and_never_change_the_pin() -> None:
    r = Rig(ORDER)
    run(r.api.flow_release("anna", "bestellung-anlegen", on=True))
    [offer] = run(r.port().offered())
    assert offer.phrases == ("neue Bestellung",)
    # Without the phrases the title still names the workflow; the release holds.
    r.flow.examples_down = True
    [plain] = run(r.port().offered())
    assert plain.phrases == () and plain.pin == offer.pin
    [listed] = run(r.api.flow_list("anna"))
    assert (listed["released"], listed["changed"]) == (True, False)
    # Phrases listed for another release of the workflow are not taken.
    r.flow.examples_down = False
    r.flow.exposed_digest = {"bestellung-anlegen": "sha256:earlier"}
    [other] = run(r.port().offered())
    assert other.phrases == () and other.pin == offer.pin


@pytest.mark.req("AR-09", "SE-25")
def test_without_flow_the_gate_offers_nothing_and_answers_a_start_neutrally() -> None:
    """ASS-31-A4: without Flow nothing is listed and a start gets the neutral refusal."""
    kc = StandInKeycloak()
    grants = RegistryGrants(
        MemoryGrantStore(),
        SealedStore.with_new_master_key(),
        GateExchange(kc.client(), ISSUER, *GATE),
    )
    app = FastAPI()
    add_gate_routes(app, grants, {"assist-core": CORE, "assist-api": API}, flow=NoFlow())
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://g")
    core = GateClient(http, caller="assist-core", secret=CORE)
    api = GateClient(http, caller="assist-api", secret=API)
    port = GateWorkflows(core, "anna", MemoryDrafts(), assistant="vera")
    assert run(port.offered()) == []
    assert run(api.flow_list("anna")) == [] and run(api.flow_mine("anna")) == []
    for attempt in (
        lambda: port.start(draft(ORDER, menge=1)),
        lambda: api.flow_release("anna", "bestellung-anlegen", on=True),
    ):
        with pytest.raises(WorkflowError) as refused:
            run(attempt())
        assert refused.value.code == "ASSIST-WORKFLOW-NOT-RELEASED"
    # Withdrawing a release changes nothing and is no error.
    run(api.flow_release("anna", "bestellung-anlegen", on=False))
    # No token was exchanged: nothing went anywhere.
    assert kc.exchanges == 0
