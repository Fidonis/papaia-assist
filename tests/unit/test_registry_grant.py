"""The registry with the person's own token through the gate (SE-02, SE-03, SE-04; ADR 0027)."""

from __future__ import annotations

import asyncio
from typing import Any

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
from app.auth.step_token import StepTokenError


def grants(kc: StandInKeycloak, store: MemoryGrantStore | None = None) -> RegistryGrants:
    exchange = GateExchange(kc.client(), ISSUER, *GATE)
    return RegistryGrants(store or MemoryGrantStore(), SealedStore.with_new_master_key(), exchange)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def claims(raw: str) -> dict[str, Any]:
    import jwt  # noqa: PLC0415

    return dict(jwt.decode(raw, options={"verify_signature": False}))


@pytest.mark.req("SE-02", "SE-04")
def test_the_gate_turns_the_persons_grant_into_a_token_for_the_registry_only() -> None:
    kc = StandInKeycloak()
    g = grants(kc)
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    assert run(g.granted("anna")) and not run(g.granted("ben"))
    c = claims(run(g.token("anna")))
    assert (c["aud"], c["sub"], c["azp"]) == (REGISTRY, "anna", "assist-gate")
    run(g.token("anna"))
    assert kc.exchanges == 1  # kept for its short lifetime, not exchanged per call


@pytest.mark.req("SE-03")
def test_a_code_of_another_person_grants_nothing() -> None:
    kc = StandInKeycloak()
    g = grants(kc)
    with pytest.raises(GrantMissingError) as exc:
        run(g.grant("anna", kc.code_for("ben"), "verifier", "http://a/cb"))
    assert exc.value.code == "ASSIST-GRANT-PERSON"
    assert not run(g.granted("anna")) and not run(g.granted("ben"))


@pytest.mark.req("SE-03")
def test_without_a_grant_or_after_revocation_there_is_no_token() -> None:
    kc = StandInKeycloak()
    store = MemoryGrantStore()
    g = grants(kc, store)
    with pytest.raises(GrantMissingError) as exc:
        run(g.token("anna"))
    assert exc.value.code == "ASSIST-GRANT-MISSING"
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    store.revoke("anna", REGISTRY)
    g.forget("anna")
    with pytest.raises(GrantMissingError):
        run(g.token("anna"))


@pytest.mark.req("SE-03")
@pytest.mark.sector("E-14", "G-11", "N-22")
def test_an_ended_session_at_the_identity_provider_ends_the_grant() -> None:
    kc = StandInKeycloak()
    g = grants(kc)
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    kc.offline.clear()  # the person ended the session, or it ran out
    with pytest.raises(GrantMissingError):
        run(g.token("anna"))


@pytest.mark.req("SE-02")
def test_a_token_with_more_than_the_registry_as_audience_is_refused() -> None:
    kc = StandInKeycloak()
    g = grants(kc)
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    kc.extra_audience = "mcp-wiki"
    with pytest.raises(StepTokenError) as exc:
        run(g.token("anna"))
    assert exc.value.code == "ASSIST-TOKEN-AUDIENCE"


@pytest.mark.req("SE-04")
def test_the_stored_grant_is_sealed() -> None:
    kc = StandInKeycloak()
    store = MemoryGrantStore()
    g = grants(kc, store)
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    [offline] = kc.offline
    [(_, row)] = store.rows.values()
    assert offline.encode() not in row.ciphertext + row.wrapped_key
    assert [e[0] for e in store.events] == ["grant.created"]


@pytest.mark.req("SE-03")
def test_a_new_grant_replaces_the_old_one_and_ends_it_at_the_identity_provider() -> None:
    kc = StandInKeycloak()
    g = grants(kc)
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    kc.browsers.clear()  # the second one in another browser
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    assert len(kc.offline) == 1


@pytest.mark.req("SE-03")
def test_a_grant_with_a_window_ends_by_itself() -> None:
    kc = StandInKeycloak()
    now = [1_000.0]
    exchange = GateExchange(kc.client(), ISSUER, *GATE)
    g = RegistryGrants(
        MemoryGrantStore(clock=lambda: now[0]),
        SealedStore.with_new_master_key(),
        exchange,
        window_s=8 * 3600,
        clock=lambda: now[0],
    )
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    assert run(g.granted("anna"))
    now[0] += 8 * 3600 + 1
    assert not run(g.granted("anna"))
    with pytest.raises(GrantMissingError):
        run(g.token("anna"))


@pytest.mark.req("SE-03", "SE-02")
def test_a_tap_of_the_person_opens_the_window() -> None:
    kc = StandInKeycloak()
    g = RegistryGrants(
        MemoryGrantStore(),
        SealedStore.with_new_master_key(),
        GateExchange(kc.client(), ISSUER, *GATE),
        window_s=3600,
    )

    async def go() -> None:
        code = await g.ask("sub-anna", "anna")
        assert code and kc.notified[-1]["message"].endswith(code)
        again = await g.ask("sub-anna", "anna")  # one request at a time
        assert again == code and len(kc.notified) == 1
        assert not await g.collect("sub-anna")  # still pending: nothing kept
        kc.decide("anna", allow=True)
        assert await g.collect("sub-anna")  # fetched once after the answer
        assert await g.granted("sub-anna")
        assert claims(await g.token("sub-anna"))["sub"] == "sub-anna"
        assert await g.ask("sub-anna", "anna") != "" and len(kc.notified) == 2  # a new request

    run(go())


@pytest.mark.req("SE-03")
def test_a_refused_or_foreign_tap_grants_nothing() -> None:
    kc = StandInKeycloak()
    g = RegistryGrants(
        MemoryGrantStore(),
        SealedStore.with_new_master_key(),
        GateExchange(kc.client(), ISSUER, *GATE),
        window_s=3600,
    )

    async def go() -> None:
        await g.ask("sub-anna", "anna")
        kc.decide("anna", allow=False)
        assert not await g.collect("sub-anna")
        assert not await g.granted("sub-anna")
        # the user name of another person: the approval would be ben's, not anna's
        await g.ask("sub-anna", "ben")
        kc.decide("ben", allow=True)
        assert not await g.collect("sub-anna")
        assert not await g.granted("sub-anna") and not await g.granted("sub-ben")
        assert not kc.offline  # the foreign session was ended at once

    run(go())


@pytest.mark.req("SE-03")
def test_the_next_use_collects_an_answered_request_by_itself() -> None:
    kc = StandInKeycloak()
    g = RegistryGrants(
        MemoryGrantStore(),
        SealedStore.with_new_master_key(),
        GateExchange(kc.client(), ISSUER, *GATE),
        window_s=3600,
    )

    async def go() -> None:
        await g.ask("sub-anna", "anna")
        kc.decide("anna", allow=True)  # the call of assist-api got lost
        assert claims(await g.token("sub-anna"))["sub"] == "sub-anna"

    run(go())


@pytest.mark.req("SE-04")
def test_the_gate_works_with_its_key_in_transit() -> None:
    from standins.transit import StandInTransit, sealer  # noqa: PLC0415

    kc = StandInKeycloak()
    g = RegistryGrants(
        MemoryGrantStore(), sealer(StandInTransit()), GateExchange(kc.client(), ISSUER, *GATE)
    )
    run(g.grant("anna", kc.code_for("anna"), "verifier", "http://a/cb"))
    assert claims(run(g.token("anna")))["sub"] == "anna"
