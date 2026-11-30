"""Every exchange of the gate goes through the kit: one audience per token (PLT-11; SE-02).

The gate refreshes the person's standing grant and exchanges the result with
`papaia_kit.exchange`: `audience=<a>` and `scope=aud-<a>`, exactly one target
per request, the issued token checked before use. A second audience is refused
before any request; the provider's refusal of an ended session ends the grant.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from standins.keycloak import GATE, ISSUER, StandInKeycloak

from app.auth.registry_grant import (
    REGISTRY,
    GateExchange,
    GrantMissingError,
    MemoryGrantStore,
    RegistryGrants,
)
from app.auth.sealed import SealedStore

EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"


class Recording(StandInKeycloak):
    """The stand-in that also keeps every exchange request as sent."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[dict[str, list[str]]] = []
        self.refuse: str | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        if form.get("grant_type") == [EXCHANGE]:
            self.sent.append(form)
            if self.refuse:
                return httpx.Response(400, json={"error": self.refuse})
        return super().handler(request)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def granted(kc: StandInKeycloak) -> tuple[GateExchange, str]:
    exchange = GateExchange(kc.client(), ISSUER, *GATE)
    grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
    run(grants.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    [offline] = kc.offline
    return exchange, offline


@pytest.mark.req("SE-02")
@pytest.mark.parametrize("target", [REGISTRY, "flow", "mcp-wiki"])
def test_an_exchange_asks_for_one_audience_and_yields_a_token_for_it_alone(target: str) -> None:
    kc = Recording()
    exchange, offline = granted(kc)
    raw, expires = run(exchange.step(offline, "anna", target))
    [form] = kc.sent
    assert form["audience"] == [target] and form["scope"] == [f"aud-{target}"]
    assert form["subject_token_type"] == form["requested_token_type"]
    claims = jwt.decode(raw, options={"verify_signature": False})
    assert claims["aud"] == target and claims["sub"] == "anna"
    assert claims["azp"] == "assist-gate"
    assert expires == claims["exp"]


@pytest.mark.req("SE-02")
@pytest.mark.parametrize("target", ["mcp-wiki mcp-docs", "wiki-mcp", ""])
def test_two_audiences_or_a_bad_name_are_refused_before_any_request(target: str) -> None:
    kc = Recording()
    exchange, offline = granted(kc)
    with pytest.raises(GrantMissingError) as exc:
        run(exchange.step(offline, "anna", target))
    assert exc.value.code == "ASSIST-GRANT-EXCHANGE"
    assert kc.sent == []


@pytest.mark.req("SE-02")
def test_a_scope_beyond_the_audience_is_not_accepted() -> None:
    kc = Recording()
    exchange, offline = granted(kc)
    with pytest.raises(GrantMissingError) as exc:
        run(exchange.step(offline, "anna", "flow", "flow"))
    assert exc.value.code == "ASSIST-GRANT-EXCHANGE"
    assert kc.sent == []
    grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
    with pytest.raises(ValueError, match="own exchange scope"):
        grants.allow("flow", "flow")
    grants.allow("flow", "aud-flow")


@pytest.mark.req("SE-03")
@pytest.mark.parametrize("error", ["invalid_grant", "invalid_token"])
def test_a_subject_the_provider_no_longer_accepts_ends_the_grant(error: str) -> None:
    kc = Recording()
    exchange, offline = granted(kc)
    kc.refuse = error
    with pytest.raises(GrantMissingError) as exc:
        run(exchange.step(offline, "anna", REGISTRY))
    assert exc.value.code == "ASSIST-GRANT-MISSING"


@pytest.mark.req("SE-02")
def test_a_refused_exchange_names_no_provider_text() -> None:
    kc = Recording()
    exchange, offline = granted(kc)
    kc.refuse = "access_denied"
    with pytest.raises(GrantMissingError) as exc:
        run(exchange.step(offline, "anna", REGISTRY))
    assert exc.value.code == "ASSIST-GRANT-EXCHANGE"
    assert "access_denied" not in str(exc.value)


@pytest.mark.req("SE-02")
def test_the_gate_uses_the_internal_endpoints_of_the_provider() -> None:
    kc = Recording()
    hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return kc.handler(request)

    internal = "http://keycloak:8080/realms/papaia/protocol/openid-connect"
    exchange = GateExchange(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        ISSUER,
        *GATE,
        token_url=f"{internal}/token",
        jwks_url=f"{internal}/certs",
    )
    grants = RegistryGrants(MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)
    run(grants.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    [offline] = kc.offline
    run(exchange.step(offline, "anna", REGISTRY))
    assert hosts and set(hosts) == {"keycloak"}
