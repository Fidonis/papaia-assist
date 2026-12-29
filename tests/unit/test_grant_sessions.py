"""When the gate ends a session at the identity provider (ADR 0039; SE-03, NF-07).

Grants a person gives in one browser session share one session there, delegations and
registry grants alike: ending it ends all of them. It is ended with the last one.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import httpx
import pytest
from standins.keycloak import GATE, ISSUER, StandInKeycloak

from app.auth.delegations import DelegationError, GateDelegations, MemoryDelegationStore
from app.auth.registry_grant import (
    GateExchange,
    GrantMissingError,
    MemoryGrantStore,
    RegistryGrants,
)
from app.auth.sealed import SealedStore

EVENT, ROOMS = "assist.event", "assist.room-check"


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Gate:
    """Both holders as `main` builds them; every grant is given in the same browser."""

    def __init__(self) -> None:
        self.kc = StandInKeycloak()
        self.revoked: list[str] = []
        self.down = False
        self.exchange = GateExchange(
            httpx.AsyncClient(transport=httpx.MockTransport(self._wire)), ISSUER, *GATE
        )
        sealed = SealedStore.with_new_master_key()
        self.delegated = MemoryDelegationStore()
        self.registered = MemoryGrantStore().share(self.delegated)
        self.delegations = GateDelegations(self.delegated, sealed, self.exchange)
        self.grants = RegistryGrants(self.registered, sealed, self.exchange)

    def _wire(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/revoke"):
            if self.down:
                raise httpx.ConnectError("down")
            self.revoked.append(request.content.decode())
        return self.kc.handler(request)

    async def delegate(self, *purposes: str) -> str:
        code = self.kc.fresh_code("anna")
        d = await self.delegations.grant(
            "anna", code, "v", "http://a/cb", purposes=frozenset(purposes), max_days=30
        )
        return str(d.id)

    async def register(self) -> None:
        await self.grants.grant("anna", self.kc.code_for("anna"), "v", "http://a/cb")

    async def registry_works(self) -> bool:
        self.grants.forget("anna")
        return bool(await self.grants.token("anna"))

    @property
    def alive(self) -> bool:
        """Whether the provider has any session of the person."""
        return bool(self.kc.offline)


@pytest.mark.req("SE-03", "NF-07")
@pytest.mark.parametrize("first", ["delegation", "registry grant"])
def test_the_session_ends_with_the_last_grant_of_either_kind(first: str) -> None:
    async def go() -> None:
        g = Gate()
        did = await g.delegate(EVENT)
        await g.register()
        assert len(set(g.kc.sessions.values())) == 1
        if first == "delegation":
            assert await g.delegations.revoke("anna", did)
            assert await g.registry_works() and g.revoked == []
            await g.grants.revoke("anna")
        else:
            await g.grants.revoke("anna")
            assert await g.delegations.subject("anna", EVENT) and g.revoked == []
            assert await g.delegations.revoke("anna", did)
        assert len(g.revoked) == 1 and not g.alive

    run(go())


@pytest.mark.req("SE-03", "NF-07")
def test_two_withdrawals_at_once_end_the_session_once() -> None:
    async def go() -> None:
        g = Gate()
        a, b = await g.delegate(EVENT), await g.delegate(ROOMS)
        await g.register()
        await asyncio.gather(
            g.delegations.revoke("anna", a),
            g.grants.revoke("anna"),
            g.delegations.revoke("anna", b),
        )
        assert len(g.revoked) == 1 and not g.alive

    run(go())


@pytest.mark.req("SE-03")
def test_a_refused_token_takes_every_grant_of_its_session_and_no_other() -> None:
    async def go() -> None:
        g = Gate()
        await g.delegate(EVENT)
        await g.delegate(ROOMS)
        await g.register()
        g.kc.browsers.clear()
        elsewhere = await g.delegate("assist.tools")
        # A token of the session was used twice: the provider ended it for all.
        [used] = [r for r in await g.delegated.of("anna") if r.purposes == frozenset({EVENT})]
        token = await g.delegations.sessions.open(used.held())
        assert token is not None
        await g.exchange.renew(token)
        assert await g.delegations.subject("anna", EVENT) is None
        # She sees at once which ones to give again, before any of them is used.
        assert [r.id for r in await g.delegations.list("anna")] == [elsewhere]
        assert not await g.grants.granted("anna")
        assert g.registered.events[-1][0] == "grant.lost"
        assert await g.delegations.subject("anna", "assist.tools")
        assert await g.delegate(EVENT) and await g.delegations.subject("anna", EVENT)

    run(go())


@pytest.mark.req("SE-03")
def test_a_grant_that_is_refused_or_not_stored_leaves_the_others_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def go() -> None:
        g = Gate()
        await g.delegate(EVENT)
        with pytest.raises(DelegationError):
            await g.delegations.grant(
                "ben",  # the code is anna's: her session, and she has a delegation in it
                g.kc.fresh_code("anna"),
                "v",
                "http://a/cb",
                purposes=frozenset({ROOMS}),
                max_days=30,
            )
        with monkeypatch.context() as m:

            async def fails(*_: Any, **__: Any) -> None:
                raise OSError

            m.setattr(g.delegated, "put", fails)
            with pytest.raises(OSError):  # noqa: PT011 - the store's own error
                await g.delegate(ROOMS)
        assert g.revoked == [] and await g.delegations.subject("anna", EVENT)

    run(go())


@pytest.mark.req("SE-03")
def test_a_next_token_that_is_not_stored_ends_the_session_only_if_nobody_needs_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fails(*_: Any) -> bool:
        raise OSError

    async def go() -> None:
        g = Gate()
        await g.delegate(EVENT)
        await g.register()
        with monkeypatch.context() as m:
            m.setattr(g.delegated, "renewed", fails)
            assert await g.delegations.subject("anna", EVENT) is None
        assert g.revoked == [] and await g.registry_works()
        with monkeypatch.context() as m:
            m.setattr(g.registered, "renewed", fails)
            with pytest.raises(GrantMissingError):
                await g.registry_works()
        assert len(g.revoked) == 1 and not g.alive

    run(go())


@pytest.mark.req("SE-03")
def test_a_withdrawal_that_cannot_read_the_others_ends_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def unread(_: str) -> Any:
        raise OSError

    async def go() -> None:
        g = Gate()
        did = await g.delegate(EVENT)
        await g.delegate(ROOMS)
        monkeypatch.setattr(g.delegated, "standing", unread)
        assert await g.delegations.revoke("anna", did)
        assert len(g.revoked) == 1

    run(go())


@pytest.mark.req("SE-03")
def test_a_grant_whose_row_was_changed_keeps_no_session_alive() -> None:
    async def go() -> None:
        g = Gate()
        did, changed = await g.delegate(EVENT), await g.delegate(ROOMS)
        row = g.delegated.rows[changed]
        g.delegated.rows[changed] = dataclasses.replace(row, purposes=frozenset({"assist.tools"}))
        assert await g.delegations.revoke("anna", did)
        assert len(g.revoked) == 1 and not g.alive

    run(go())


@pytest.mark.req("SE-03", "NF-07")
def test_all_delegations_withdrawn_one_by_one_end_every_session() -> None:
    async def go() -> None:
        g = Gate()
        await g.delegate(EVENT, "assist.tools")
        await g.delegate(ROOMS)
        g.kc.browsers.clear()
        await g.delegate(ROOMS, "assist.tools")
        for row in await g.delegations.list("anna"):
            for purpose in sorted(row.purposes):
                assert await g.delegations.revoke("anna", row.id, purpose)
        assert not g.alive and len(g.revoked) == 2  # noqa: PLR2004 - one for each session

    run(go())


@pytest.mark.req("SE-03", "NF-07")
def test_whoever_left_has_no_session_at_the_provider() -> None:
    async def go() -> None:
        g = Gate()
        await g.delegate(EVENT)
        await g.register()
        g.registered.revoke("anna", "papaia-connect")  # withdrawn on the page before
        g.kc.browsers.clear()
        ended = await g.delegate(ROOMS)
        # Its days are over, but its session at the provider is not.
        g.delegated.rows[ended] = dataclasses.replace(g.delegated.rows[ended], expires_at=1.0)
        g.down = True
        with pytest.raises(GrantMissingError) as exc:
            await g.grants.leave("anna")
        assert (exc.value.code, exc.value.detail) == ("ASSIST-GRANT-IDP", "no_answer")
        assert g.alive and g.delegated.rows and g.registered.rows  # to be tried again
        g.down = False
        await g.grants.leave("anna")
        assert not (g.kc.offline or g.delegated.rows or g.registered.rows)
        await g.grants.leave("anna")  # nothing left to do

    run(go())


@pytest.mark.req("SE-03")
def test_with_a_wrong_key_of_the_gate_no_row_of_a_leaver_goes() -> None:
    async def go() -> None:
        g = Gate()
        await g.delegate(EVENT)
        keys, g.kc.client_keys = g.kc.client_keys, {}
        with pytest.raises(GrantMissingError) as exc:
            await g.grants.leave("anna")
        assert exc.value.detail == "invalid_client" and g.alive and g.delegated.rows
        g.kc.client_keys = keys
        await g.grants.leave("anna")
        assert not (g.kc.offline or g.delegated.rows)

    run(go())


@pytest.mark.req("SE-03")
def test_a_row_that_does_not_open_is_named_and_goes(caplog: pytest.LogCaptureFixture) -> None:
    async def go() -> None:
        g = Gate()
        did = await g.delegate(EVENT)
        row = g.delegated.rows[did]
        g.delegated.rows[did] = dataclasses.replace(row, purposes=frozenset({ROOMS}))
        await g.grants.leave("anna")
        assert not g.delegated.rows and g.revoked == [] and did in caplog.text

    run(go())


@pytest.mark.req("SE-03")
def test_an_old_token_that_cannot_be_read_stops_the_new_grant_before_it_is_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fails(_: Any) -> str:
        raise OSError

    async def go() -> None:
        g = Gate()
        did = await g.delegate(EVENT)
        with monkeypatch.context() as m:
            m.setattr(g.delegations.sessions, "open", fails)
            with pytest.raises(OSError):  # noqa: PT011 - the key service's own error
                await g.delegate(EVENT)
        assert list(g.delegated.rows) == [did]

    run(go())


INTERNAL = "https://keycloak:8443/realms/papaia/protocol/openid-connect"


@pytest.mark.req("SE-03", "NF-07")
def test_the_last_purpose_ends_the_session_at_the_internal_address() -> None:
    """The public address of the provider is not reachable from a container."""

    async def go() -> None:
        g = Gate()

        def wire(request: httpx.Request) -> httpx.Response:
            if request.url.host != "keycloak":
                raise httpx.ConnectError("the browser's address")
            assert str(request.url).startswith(INTERNAL)
            return g._wire(request)

        exchange = GateExchange(
            httpx.AsyncClient(transport=httpx.MockTransport(wire)),
            ISSUER,
            *GATE,
            token_url=f"{INTERNAL}/token",
            jwks_url=f"{INTERNAL}/certs",
        )
        g.exchange = g.delegations.provider = g.delegations.sessions.provider = exchange
        did = await g.delegate(EVENT, ROOMS)
        assert await g.delegations.revoke("anna", did, EVENT)
        assert g.revoked == [] and g.kc.offline  # the other purpose uses the session
        assert await g.delegations.subject("anna", ROOMS)
        assert await g.delegations.revoke("anna", did, ROOMS)
        assert len(g.revoked) == 1 and not g.alive
        # The approval on another device is asked for beside it.
        rid, _, _ = await exchange.ciba_start("anna", "Assist-1")
        assert rid in g.kc.ciba

    run(go())


async def _settle(ready: Any) -> None:
    for _ in range(200):
        if ready():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("nothing happened")


@pytest.mark.req("SE-03", "NF-07")
def test_a_session_the_provider_did_not_end_is_ended_on_a_later_try(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.auth.renewal.END_AGAIN_S", (0.01,) * 50)

    async def go() -> None:
        g = Gate()
        did = await g.delegate(EVENT)
        g.down = True
        assert await g.delegations.revoke("anna", did)
        # The purpose is gone at once, the session is not.
        assert await g.delegations.list("anna") == [] and g.alive
        assert await g.delegations.subject("anna", EVENT) is None
        await asyncio.sleep(0.03)
        assert g.revoked == []
        g.down = False
        await _settle(lambda: not g.alive)
        assert len(g.revoked) == 1

    run(go())


@pytest.mark.req("SE-03", "NF-07")
def test_a_later_try_leaves_a_session_that_a_new_grant_uses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.auth.renewal.END_AGAIN_S", (0.02,) * 3)

    async def go() -> None:
        g = Gate()
        did = await g.delegate(EVENT)
        g.down = True
        await g.delegations.revoke("anna", did)
        await g.delegate(EVENT)  # again in the same browser session
        g.down = False
        await _settle(lambda: not g.delegations.sessions._ending)
        assert g.revoked == [] and await g.delegations.subject("anna", EVENT)

    run(go())
