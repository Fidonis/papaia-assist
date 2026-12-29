"""Internal calls to assist-gate for the registry grant (SE-02, SE-03, AR-08; ADR 0027)."""

from __future__ import annotations

import asyncio
import base64
import os
import time
from typing import Any

import httpx
import jwt
import pytest
from fastapi import FastAPI
from standins.connect import StandInRegistry
from standins.keycloak import GATE, ISSUER, StandInKeycloak

from app.auth.registry_grant import (
    GateExchange,
    GrantMissingError,
    MemoryGrantStore,
    RegistryGrants,
)
from app.auth.sealed import SealedStore
from app.auth.transit import TransitError
from app.connectors.connect import ConnectClient, ConnectError
from app.services.gate_link import GateClient, PersonFirstToken, add_gate_routes


def secret() -> str:
    return "whsec_" + base64.b64encode(os.urandom(32)).decode()


CORE, API = secret(), secret()


def gate() -> tuple[FastAPI, StandInKeycloak, RegistryGrants]:
    kc = StandInKeycloak()
    grants = RegistryGrants(
        MemoryGrantStore(),
        SealedStore.with_new_master_key(),
        GateExchange(kc.client(), ISSUER, *GATE),
    )
    app = FastAPI()
    add_gate_routes(app, grants, {"assist-core": CORE, "assist-api": API})
    return app, kc, grants


def client(app: FastAPI, caller: str, key: str) -> GateClient:
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gate")
    return GateClient(http, caller=caller, secret=key)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.mark.req("SE-03", "AR-08")
def test_the_api_hands_in_a_code_and_the_core_gets_the_persons_token() -> None:
    app, kc, _ = gate()
    api, core = client(app, "assist-api", API), client(app, "assist-core", CORE)
    assert not run(api.granted("anna"))
    run(api.grant("anna", kc.code_for("anna"), "v", "http://a/cb"))
    assert run(api.granted("anna"))
    claims = jwt.decode(run(core.registry_token("anna")), options={"verify_signature": False})
    assert (claims["sub"], claims["aud"]) == ("anna", "papaia-connect")


@pytest.mark.req("SE-03", "AR-08")
def test_the_core_ends_the_sessions_of_a_person_who_left(monkeypatch: pytest.MonkeyPatch) -> None:
    app, kc, grants = gate()
    api, core = client(app, "assist-api", API), client(app, "assist-core", CORE)
    run(api.grant("anna", kc.code_for("anna"), "v", "http://a/cb"))
    with pytest.raises(GrantMissingError):
        run(api.leave("anna"))  # not a call of assist-api
    keys, kc.client_keys = kc.client_keys, {}
    with pytest.raises(GrantMissingError) as exc:
        run(core.leave("anna"))
    assert exc.value.detail == "invalid_client" and kc.offline
    kc.client_keys = keys

    async def sealed(_: Any) -> str:
        raise TransitError("transit decrypt refused with 503")

    with monkeypatch.context() as m:
        m.setattr(grants.sessions, "open", sealed)
        with pytest.raises(GrantMissingError) as exc:
            run(core.leave("anna"))
    assert exc.value.detail == "key_service" and kc.offline
    run(core.leave("anna"))
    assert not kc.offline and not run(grants.granted("anna"))


@pytest.mark.req("SE-03")
@pytest.mark.parametrize("body", [b"Internal Server Error", b"", b"[]"])
def test_an_answer_that_is_no_json_object_holds_the_erasure_too(body: bytes) -> None:
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(500, content=body)),
        base_url="http://assist-gate:8000",
    )
    with pytest.raises(GrantMissingError) as exc:
        run(GateClient(http, caller="assist-core", secret=CORE).leave("anna"))
    assert (exc.value.code, exc.value.detail) == ("ASSIST-GRANT-IDP", "http_500")


@pytest.mark.req("AR-08")
def test_each_service_may_only_make_its_own_calls() -> None:
    app, kc, _ = gate()
    api_as_core = client(app, "assist-core", API)  # wrong secret for the caller
    with pytest.raises(GrantMissingError) as exc:
        run(api_as_core.registry_token("anna"))
    assert exc.value.code == "ASSIST-GATE-CALLER"
    core = client(app, "assist-core", CORE)
    with pytest.raises(GrantMissingError) as exc:  # the core hands in no codes
        run(core.grant("anna", kc.code_for("anna"), "v", "http://a/cb"))
    assert exc.value.code == "ASSIST-GATE-CALLER"
    api = client(app, "assist-api", API)
    with pytest.raises(GrantMissingError):  # the api gets no tokens
        run(api.registry_token("anna"))


@pytest.mark.req("SE-03")
def test_a_code_of_another_person_is_refused_by_the_gate() -> None:
    app, kc, _ = gate()
    api = client(app, "assist-api", API)
    with pytest.raises(GrantMissingError) as exc:
        run(api.grant("anna", kc.code_for("ben"), "v", "http://a/cb"))
    assert exc.value.code == "ASSIST-GRANT-PERSON"


@pytest.mark.req("SE-02", "SE-04")
def test_the_core_uses_the_persons_token_and_falls_back_only_where_allowed() -> None:
    app, kc, _ = gate()
    core = client(app, "assist-core", CORE)
    reg = StandInRegistry()
    reg.add("anna", password="pw-anna")

    async def service_token() -> str:
        return "svc-token"

    async def accounts(token: Any) -> list[Any]:
        return list(await ConnectClient(reg.client(), token, service="assist").accounts("anna"))

    # standard: without a grant the service's own token (the registry asks for a mandate)
    assert run(accounts(PersonFirstToken(core, "anna", service_token)))
    # kritis: no fallback, a missing grant stops the call
    with pytest.raises(ConnectError) as exc:
        run(accounts(PersonFirstToken(core, "anna", None)))
    assert exc.value.code == "ASSIST-GRANT-MISSING"
    run(client(app, "assist-api", API).grant("anna", kc.code_for("anna"), "v", "http://a/cb"))
    assert run(accounts(PersonFirstToken(core, "anna", None)))
    assert reg.by_person == ["anna"]


@pytest.mark.req("AR-08")
def test_a_replayed_request_is_refused() -> None:
    app, _, _ = gate()
    from app.channels.codec import signed  # noqa: PLC0415

    body, headers = signed({"person": "anna"}, CORE, now=int(time.time()))
    headers["x-assist-caller"] = "assist-core"

    async def twice() -> list[int]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://gate"
        ) as http:
            out = []
            for _ in range(2):
                r = await http.post("/internal/registry/token", content=body, headers=headers)
                out.append(r.status_code)
            return out

    first, second = run(twice())
    assert first == 404 and second == 401  # 404: no grant yet; then a replay


@pytest.mark.req("SE-03", "SE-02")
def test_without_a_grant_under_kritis_the_core_asks_the_person_for_a_tap() -> None:
    kc = StandInKeycloak()
    grants = RegistryGrants(
        MemoryGrantStore(),
        SealedStore.with_new_master_key(),
        GateExchange(kc.client(), ISSUER, *GATE),
        window_s=3600,
    )
    app = FastAPI()
    add_gate_routes(app, grants, {"assist-core": CORE, "assist-api": API})
    core = client(app, "assist-core", CORE)
    api = client(app, "assist-api", API)
    token = PersonFirstToken(core, "sub-anna", None, login_hint="anna")

    async def go() -> None:
        with pytest.raises(GrantMissingError) as exc:
            await token()
        assert exc.value.code == "ASSIST-GRANT-APPROVAL-PENDING"
        assert kc.notified  # the identity provider tells the person
        kc.decide("anna", allow=True)
        await api.collect("sub-anna")
        assert jwt.decode(await token(), options={"verify_signature": False})["sub"] == "sub-anna"

    run(go())


@pytest.mark.req("AR-08")
def test_only_the_core_may_ask_for_a_tap() -> None:
    app, _, _ = gate()
    with pytest.raises(GrantMissingError) as exc:
        run(client(app, "assist-api", API).ask("anna", "anna"))
    assert exc.value.code == "ASSIST-GATE-CALLER"


@pytest.mark.req("SE-03")
def test_the_code_of_the_request_travels_with_the_refusal() -> None:
    kc = StandInKeycloak()
    grants = RegistryGrants(
        MemoryGrantStore(),
        SealedStore.with_new_master_key(),
        GateExchange(kc.client(), ISSUER, *GATE),
        window_s=3600,
    )
    app = FastAPI()
    add_gate_routes(app, grants, {"assist-core": CORE, "assist-api": API})
    token = PersonFirstToken(client(app, "assist-core", CORE), "sub-anna", None, login_hint="anna")
    with pytest.raises(GrantMissingError) as exc:
        run(token())
    assert exc.value.detail and kc.notified[-1]["message"] == exc.value.detail
