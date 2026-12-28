"""A tool server of the platform is listed and called with the person's token (ADR 0032).

The server is the tool endpoint of the running papaia Flow of
`tests/live/flow_stack` (`/mcp/use`, audience `flow`). Needs the development
Keycloak (`make dev-up`) and `ASSIST_LIVE_FLOW_CA` naming the trust bundle of
that stack's API.
"""

from __future__ import annotations

import asyncio
import os
import ssl
from typing import Any

import httpx
import jwt
import pytest
from dev_identity import KeycloakExchange, dev_auth

from app.auth.registry_grant import GateExchange, MemoryGrantStore, RegistryGrants
from app.auth.sealed import SealedStore
from app.core.content import DataClass
from app.core.platform_tools import ALL, PERSONS, Server, ToolError
from app.services.gate_tools import MemoryToolStore, ToolLink

pytestmark = [pytest.mark.live, pytest.mark.stack]

ISSUER = "http://localhost:56080/realms/papaia"
URL = "https://localhost:56843/mcp/use"


@pytest.mark.req("AR-05", "SE-02", "SE-21", "AR-09")
def test_the_gate_lists_releases_and_calls_tools_of_the_live_flow_as_the_person() -> None:
    with KeycloakExchange.from_dev_values() as dev:
        offline = {p: dev.grant_for_dev_user(p).offline_token for p in ("anna", "erik")}
    sub = {p: jwt.decode(t, options={"verify_signature": False})["sub"] for p, t in offline.items()}
    ca = os.environ["ASSIST_LIVE_FLOW_CA"]
    # A server that is not described by a catalog entry: its tools are listed live.
    flow = Server(
        name="flow",
        title="Flow",
        url=URL,
        audience="flow",
        scope="aud-flow",
        data_class=DataClass.INTERNAL,
        ca_file=ca,
    )
    store = MemoryToolStore()

    async def go() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10) as idp:
            exchange = GateExchange(idp, ISSUER, "assist-gate", dev_auth("assist-gate"))
            grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
            link = ToolLink(
                lambda: (flow,),
                grants,
                store,
                http=lambda s: httpx.AsyncClient(
                    timeout=20, verify=ssl.create_default_context(cafile=s.ca_file)
                ),
            )
            for person, token in offline.items():
                await grants.keep(sub[person], token)
            out: dict[str, Any] = {}
            [server] = await link.listed(sub["erik"])
            out["error"], out["tools"] = server["error"], [t["tool"] for t in server["tools"]]
            out["before"] = await link.offers(sub["anna"])
            try:
                await link.release(sub["erik"], "flow", "run_workflow", scope=ALL, reads_only=False)
                out["write"] = ""
            except ToolError as exc:
                out["write"] = exc.code
            await link.release(sub["erik"], "flow", "find_workflows", scope=ALL, reads_only=True)
            await link.release(sub["erik"], "flow", "get_run", scope=PERSONS, reads_only=True)
            out["offered"] = [(o["tool"], o["pin"]) for o in await link.offers(sub["anna"])]
            pin = dict(out["offered"])["find_workflows"]
            ask = {"purpose": "Bestellung anlegen"}
            out["found"] = await link.call(sub["anna"], "flow", "find_workflows", pin, ask)
            try:
                await link.call(sub["anna"], "flow", "find_workflows", pin, {**ask, "also": "x"})
                out["extra"] = ""
            except ToolError as exc:
                out["extra"] = exc.code
            return out

    out = asyncio.run(go())
    assert out["error"] == "" and {"find_workflows", "get_run", "run_workflow"} <= set(out["tools"])
    assert out["before"] == []
    # What changes something is not released for a direct call.
    assert out["write"] == "ASSIST-TOOLS-WRITE"
    # Released on request and not asked for: not offered to Anna.
    assert [t for t, _ in out["offered"]] == ["find_workflows"]
    assert out["found"]["data_class"] == "internal" and "bestellung-anlegen" in out["found"]["text"]
    assert out["extra"] == "ASSIST-TOOL-ARGUMENTS"
    assert [e[0] for e in store.events] == ["tool.released", "tool.released"]
    # Both attempts count towards the day; neither entry says what was asked.
    assert [(c["tool"], c["outcome"]) for c in store.called] == [
        ("find_workflows", "ok"),
        ("find_workflows", "ASSIST-TOOL-ARGUMENTS"),
    ]
