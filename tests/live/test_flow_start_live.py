"""A workflow of a running papaia Flow is listed and started with the person's token (ADR 0031).

Needs the development Keycloak (`make dev-up`), the stack of
`tests/live/flow_stack` with the workflow `bestellung-anlegen` released in
Flow, and `ASSIST_LIVE_FLOW_CA` naming the trust bundle of that stack's API.
"""

from __future__ import annotations

import asyncio
import os
import ssl
import uuid

import httpx
import jwt
import pytest
from dev_identity import KeycloakExchange, dev_auth

from app.auth.registry_grant import GateExchange, MemoryGrantStore, RegistryGrants
from app.auth.sealed import SealedStore
from app.core.workflow_start import Draft, WorkflowError, offer_from
from app.services.gate_flow import FlowLink, MemoryReleases

pytestmark = [pytest.mark.live, pytest.mark.stack]

ISSUER = "http://localhost:56080/realms/papaia"
FLOW = "https://localhost:56843"
WORKFLOW = "bestellung-anlegen"


@pytest.mark.req("FA-61", "SE-03", "SE-22", "FA-06")
def test_the_gate_lists_and_starts_a_workflow_of_the_live_flow_as_the_person() -> None:
    with KeycloakExchange.from_dev_values() as dev:
        offline = {p: dev.grant_for_dev_user(p).offline_token for p in ("anna", "erik")}
    sub = {p: jwt.decode(t, options={"verify_signature": False})["sub"] for p, t in offline.items()}

    async def go() -> tuple[list[str], str, str]:
        async with (
            httpx.AsyncClient(timeout=10) as idp,
            httpx.AsyncClient(
                base_url=FLOW,
                verify=ssl.create_default_context(cafile=os.environ["ASSIST_LIVE_FLOW_CA"]),
                timeout=20,
            ) as flow,
        ):
            exchange = GateExchange(idp, ISSUER, "assist-gate", dev_auth("assist-gate"))
            grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
            link = FlowLink(flow, grants, MemoryReleases())
            for person, token in offline.items():
                await grants.keep(sub[person], token)
            # Not released by the organisation: Flow lists it, the assistant does not offer it.
            before = [str(e["workflow"]) for e in await link.offers(sub["anna"])]
            await link.release(sub["erik"], WORKFLOW, on=True)
            [entry] = [e for e in await link.offers(sub["anna"]) if e["workflow"] == WORKFLOW]
            offer = offer_from(entry)
            assert offer is not None
            draft = Draft(
                workflow=WORKFLOW,
                pin=offer.pin,
                key=f"assist-live-{uuid.uuid4().hex}",
                values={"artikel": "Toner schwarz", "menge": 5},
            )
            first = await link.start(sub["anna"], draft)
            again = await link.start(sub["anna"], draft)
            # Every person of the development realm has a role in Flow by now;
            # that Flow's refusal reaches the person is checked against the stand-in.
            return before, first, again

    before, first, again = asyncio.run(go())
    assert WORKFLOW not in before
    assert first and first == again  # one request, one run (FA-06)


@pytest.mark.req("SE-24")
def test_the_gate_refuses_input_that_does_not_fit_before_flow_sees_it() -> None:
    with KeycloakExchange.from_dev_values() as dev:
        offline = {p: dev.grant_for_dev_user(p).offline_token for p in ("anna", "erik")}
    sub = {p: jwt.decode(t, options={"verify_signature": False})["sub"] for p, t in offline.items()}

    async def go() -> str:
        async with (
            httpx.AsyncClient(timeout=10) as idp,
            httpx.AsyncClient(
                base_url=FLOW,
                verify=ssl.create_default_context(cafile=os.environ["ASSIST_LIVE_FLOW_CA"]),
                timeout=20,
            ) as flow,
        ):
            exchange = GateExchange(idp, ISSUER, "assist-gate", dev_auth("assist-gate"))
            grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
            link = FlowLink(flow, grants, MemoryReleases())
            for person, token in offline.items():
                await grants.keep(sub[person], token)
            await link.release(sub["erik"], WORKFLOW, on=True)
            [entry] = await link.offers(sub["anna"])
            offer = offer_from(entry)
            assert offer is not None
            bad = Draft(
                workflow=WORKFLOW, pin=offer.pin, key="assist-live-bad", values={"menge": 0}
            )
            try:
                await link.start(sub["anna"], bad)
            except WorkflowError as exc:
                return exc.code
            return ""

    assert asyncio.run(go()) == "ASSIST-TOOL-ARGUMENTS"
