"""The person's grant becomes a token for papaia Flow at the live identity provider (ADR 0029).

Needs the development Keycloak (`make dev-up`). Only the exchange is checked
here: Flow itself is not started, and the claim `person_id` that Flow reads
comes from Flow's own realm setup, not from this realm.
"""

from __future__ import annotations

import asyncio

import httpx
import jwt
import pytest
from dev_identity import KeycloakExchange, dev_auth

from app.auth.registry_grant import GateExchange, MemoryGrantStore, RegistryGrants
from app.auth.sealed import SealedStore

pytestmark = [pytest.mark.live, pytest.mark.stack]

ISSUER = "http://localhost:56080/realms/papaia"


@pytest.mark.req("SE-03", "AR-08")
def test_the_grant_of_the_person_is_exchanged_for_the_audience_of_flow() -> None:
    with KeycloakExchange.from_dev_values() as dev:
        offline = dev.grant_for_dev_user("anna").offline_token

    async def go() -> tuple[dict[str, object], dict[str, object]]:
        async with httpx.AsyncClient(timeout=10) as http:
            exchange = GateExchange(http, ISSUER, "assist-gate", dev_auth("assist-gate"))
            sub = jwt.decode(offline, options={"verify_signature": False})["sub"]
            grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
            grants.allow("flow", "aud-flow")
            await grants.keep(sub, offline)
            flow = jwt.decode(await grants.token(sub, "flow"), options={"verify_signature": False})
            reg = jwt.decode(await grants.token(sub), options={"verify_signature": False})
            return flow, reg

    flow, registry = asyncio.run(go())
    # Exactly one audience each: a token for Flow is of no use at the registry.
    assert flow["aud"] == "flow" and registry["aud"] == "papaia-connect"
    assert flow["azp"] == "assist-gate" and flow["sub"] == registry["sub"]
    # A person, not a service account: Flow refuses a person token with client_id.
    assert "client_id" not in flow
