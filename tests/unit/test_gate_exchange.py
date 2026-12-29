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

from app.auth import registry_grant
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
    subject = run(exchange.renew(offline)).access
    return exchange, subject


@pytest.mark.req("SE-02")
@pytest.mark.parametrize("target", [REGISTRY, "flow", "mcp-wiki"])
def test_an_exchange_asks_for_one_audience_and_yields_a_token_for_it_alone(target: str) -> None:
    kc = Recording()
    exchange, subject = granted(kc)
    raw, expires = run(exchange.step(subject, "anna", target))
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
    exchange, subject = granted(kc)
    with pytest.raises(GrantMissingError) as exc:
        run(exchange.step(subject, "anna", target))
    assert exc.value.code == "ASSIST-GRANT-EXCHANGE"
    assert kc.sent == []


@pytest.mark.req("SE-02")
def test_a_scope_beyond_the_audience_is_not_accepted() -> None:
    kc = Recording()
    exchange, subject = granted(kc)
    with pytest.raises(GrantMissingError) as exc:
        run(exchange.step(subject, "anna", "flow", "flow"))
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
    exchange, subject = granted(kc)
    kc.refuse = error
    with pytest.raises(GrantMissingError) as exc:
        run(exchange.step(subject, "anna", REGISTRY))
    assert exc.value.code == "ASSIST-GRANT-MISSING"


@pytest.mark.req("SE-02")
def test_a_refused_exchange_names_no_provider_text() -> None:
    kc = Recording()
    exchange, subject = granted(kc)
    kc.refuse = "access_denied"
    with pytest.raises(GrantMissingError) as exc:
        run(exchange.step(subject, "anna", REGISTRY))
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
    subject = run(exchange.renew(offline)).access
    run(exchange.step(subject, "anna", REGISTRY))
    assert hosts and set(hosts) == {"keycloak"}


@pytest.mark.req("SE-02")
def test_every_assertion_of_the_gate_names_the_issuer_on_the_internal_endpoints() -> None:
    # Keycloak with a fixed host name checks the audience of a client assertion against
    # its public addresses; the gate posts to the internal endpoints all the same.
    kc = Recording()
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        if "client_assertion" in form:
            claims = jwt.decode(form["client_assertion"][0], options={"verify_signature": False})
            seen.append((str(request.url), claims["aud"]))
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
    subject = run(exchange.renew(offline)).access
    assert run(exchange.step(subject, "anna", REGISTRY))
    # Code (the gate's own request) and exchange (through the kit) both went out.
    assert len(seen) >= 2 and len(kc.sent) == 1  # noqa: PLR2004
    for url, audience in seen:
        assert url == f"{internal}/token"
        assert audience == ISSUER


@pytest.mark.req("SE-02")
def test_the_kits_transport_posts_only_to_the_token_endpoint() -> None:
    posted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        posted.append(str(request.url))
        return httpx.Response(200, json={})

    internal = "http://keycloak:8080/realms/papaia/protocol/openid-connect"
    transport = registry_grant._LoopTransport(  # noqa: SLF001 - the kit's transport of the gate
        httpx.AsyncClient(transport=httpx.MockTransport(handler)), {ISSUER: f"{internal}/token"}
    )

    async def both() -> tuple[int, bytes]:
        transport.loop = asyncio.get_running_loop()
        with pytest.raises(OSError, match="no route"):
            await asyncio.to_thread(transport.post_form, "http://elsewhere.test/token", {}, {}, 5.0)
        return await asyncio.to_thread(transport.post_form, ISSUER, {}, {}, 5.0)

    status, _ = run(both())
    assert status == 200  # noqa: PLR2004
    assert posted == [f"{internal}/token"]


@pytest.mark.req("SE-03")
@pytest.mark.parametrize(
    ("status", "error", "why"),
    [
        (200, "", None),
        (200, "invalid_token", None),
        (400, "invalid_token", None),
        (400, "invalid_grant", None),
        (404, "", None),
        (405, "", None),
        (400, "invalid_client", "invalid_client"),
        (400, "unauthorized_client", "unauthorized_client"),
        (400, "", "http_400"),
        (400, "eyJ.Secret", "http_400"),
        (401, "invalid_client", "invalid_client"),
        (429, "", "http_429"),
        (503, "", "http_503"),
    ],
)
def test_only_what_is_said_of_the_session_counts_as_its_end(
    status: int, error: str, why: str | None
) -> None:
    answer = httpx.Response(status, json={"error": error} if error else None)
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: answer))
    assert run(GateExchange(http, ISSUER, *GATE).end("token")) == why
