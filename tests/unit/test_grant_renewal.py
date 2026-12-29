"""Renewing a grant whose offline token is good for one use (ADR 0039; SE-03, SE-04).

The stand-in rotates as the core's realm does: a token presented twice ends the
session. Both holders are held to the same rules: the delegations and the grant
for the registry.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from typing import Any

import httpx
import pytest
from standins.keycloak import GATE, ISSUER, StandInKeycloak

from app.auth import renewal
from app.auth.delegations import GateDelegations, MemoryDelegationStore
from app.auth.registry_grant import (
    GateExchange,
    GrantMissingError,
    MemoryGrantStore,
    RegistryGrants,
)
from app.auth.renewal import Renewed
from app.auth.sealed import SealedStore

EVENT = "assist.event"


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Delegated:
    """`GateDelegations`, driven as the other holder."""

    def __init__(self) -> None:
        self.kc = StandInKeycloak()
        self.exchange = GateExchange(self.kc.client(), ISSUER, *GATE)
        self.store: Any = MemoryDelegationStore()
        self.sealed = SealedStore.with_new_master_key()
        self.gate: Any = self.another()

    def another(self) -> Any:
        """A second process of the gate on the same rows."""
        return GateDelegations(self.store, self.sealed, self.exchange)

    async def grant(self) -> None:
        purposes = frozenset({EVENT, "assist.tools"})
        await self.gate.grant(
            "anna", self.kc.fresh_code("anna"), "v", "http://a/cb", purposes=purposes, max_days=30
        )

    async def use(self, gate: Any = None) -> str:
        """A token for the archive; `GrantMissingError` as the callers see it."""
        subject = await (gate or self.gate).subject("anna", EVENT)
        if subject is None:
            raise GrantMissingError("none")
        raw, _ = await self.exchange.step(subject, "anna", "mcp-docs")
        return str(raw)

    async def stored(self) -> str | None:
        rows = await self.store.of("anna")
        token: str | None = await self.gate.sessions.open(rows[0].held()) if rows else None
        return token

    async def withdraw(self) -> None:
        [row] = await self.store.of("anna")
        await self.gate.revoke("anna", row.id)

    async def erase(self) -> None:
        self.store.rows.clear()

    def terms(self) -> Any:
        [row] = self.store.rows.values()
        return row.id, row.purposes, row.granted_at, row.expires_at


class Registry(Delegated):
    def __init__(self) -> None:
        super().__init__()
        self.store = MemoryGrantStore()
        self.gate = self.another()

    def another(self) -> Any:
        return RegistryGrants(self.store, self.sealed, self.exchange, window_s=3600)

    async def grant(self) -> None:
        await self.gate.grant("anna", self.kc.code_for("anna"), "v", "http://a/cb")

    async def use(self, gate: Any = None) -> str:
        g = gate or self.gate
        g.forget("anna")  # past the lifetime of the token in memory
        return str(await g.token("anna"))

    async def stored(self) -> str | None:
        held = self.store.own("anna")
        token: str | None = await self.gate.sessions.open(held[0]) if held else None
        return token

    async def withdraw(self) -> None:
        await self.gate.revoke("anna")

    def terms(self) -> Any:
        return [gid for gid, _ in self.store.rows.values()], dict(self.store.ends)


@pytest.fixture(params=[Delegated, Registry])
def held(request: pytest.FixtureRequest) -> Delegated:
    h: Delegated = request.param()
    run(h.grant())
    return h


def missing(h: Delegated) -> str:
    with pytest.raises(GrantMissingError) as exc:
        run(h.use())
    return exc.value.code


def lost(h: Delegated) -> None:
    """Nothing is left of the grant, and nothing is presented for it any more."""
    before = list(h.kc.presented)
    assert missing(h) == "ASSIST-GRANT-MISSING" and run(h.stored()) is None
    assert h.kc.presented == before


@pytest.mark.req("SE-03")
def test_every_use_presents_the_token_the_last_one_brought(held: Delegated) -> None:
    terms = held.terms()
    for _ in range(3):
        [newest] = held.kc.offline
        assert run(held.stored()) == newest
        assert run(held.use())
        assert held.kc.presented[-1] == newest
    assert len(set(held.kc.presented)) == 3  # noqa: PLR2004 - each token once
    assert held.terms() == terms  # the same grant; its end does not move


@pytest.mark.req("SE-03", "NF-07")
def test_uses_at_once_wait_for_each_other_and_none_presents_a_used_token(held: Delegated) -> None:
    async def go() -> list[str]:
        gates = [held.gate, held.another(), held.another()]
        return list(await asyncio.gather(*(held.use(g) for g in gates)))

    assert len(run(go())) == 3  # noqa: PLR2004
    assert len(set(held.kc.presented)) == len(held.kc.presented) == 3  # noqa: PLR2004
    assert [run(held.stored())] == list(held.kc.offline)


@pytest.mark.req("SE-03")
def test_the_token_is_stored_before_the_access_token_is_used(
    held: Delegated, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refused(*_: Any) -> None:
        # The exchange starts: the newest token is in the store already.
        assert [await held.stored()] == list(held.kc.offline)
        raise GrantMissingError("refused", "ASSIST-GRANT-EXCHANGE")

    monkeypatch.setattr(held.exchange, "_exchange", refused)
    assert missing(held) == "ASSIST-GRANT-EXCHANGE"
    monkeypatch.undo()
    assert run(held.use())


@pytest.mark.req("SE-03")
def test_a_lost_answer_is_tried_again_and_a_used_token_is_refused_then(held: Delegated) -> None:
    def silence() -> None:
        held.kc.after = None
        raise httpx.ReadTimeout("no answer")

    held.kc.after = silence
    assert missing(held) == "ASSIST-GRANT-IDP"
    assert run(held.stored()) == held.kc.presented[0]  # nobody knows yet
    assert missing(held) == "ASSIST-GRANT-MISSING"  # it had been used up
    assert held.kc.presented == [held.kc.presented[0]] * 2 and not held.kc.offline
    lost(held)


@pytest.mark.req("SE-03")
def test_a_provider_that_is_not_reached_costs_nothing(held: Delegated) -> None:
    def refused() -> None:
        held.kc.before = None
        raise httpx.ConnectError("refused")

    held.kc.before = refused
    assert missing(held) == "ASSIST-GRANT-IDP"
    assert run(held.use())


@pytest.mark.req("SE-03", "AR-08")
def test_a_refused_client_says_nothing_of_the_grant(held: Delegated) -> None:
    keys, held.kc.client_keys = held.kc.client_keys, {}
    assert missing(held) == "ASSIST-GRANT-IDP"
    held.kc.client_keys = keys
    assert run(held.use())


@pytest.mark.req("SE-03", "SE-04")
def test_a_token_that_cannot_be_stored_is_ended_and_named_nowhere(
    held: Delegated, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def fails(_: str, row: Any) -> bool:
        del row
        raise RuntimeError(f"cannot store {next(iter(held.kc.offline))}")

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(held.store, "renewed", fails)
    with pytest.raises(GrantMissingError) as exc:
        run(held.use())
    monkeypatch.undo()
    assert exc.value.code == "ASSIST-GRANT-MISSING" and not held.kc.offline
    assert "storing failed (RuntimeError)" in caplog.text
    assert not any(t in caplog.text + str(exc.value) for t in held.kc.sessions)
    lost(held)


@pytest.mark.req("SE-03")
def test_a_process_that_dies_before_the_provider_heard_it_costs_nothing(held: Delegated) -> None:
    def dies() -> None:
        held.kc.before = None
        raise SystemExit

    held.kc.before = dies
    with pytest.raises(SystemExit):
        run(held.use())
    assert run(held.use())


@pytest.mark.req("SE-03")
def test_a_process_that_dies_with_the_answer_leaves_a_grant_the_provider_refuses(
    held: Delegated,
) -> None:
    def dies() -> None:
        held.kc.after = None
        raise SystemExit

    held.kc.after = dies
    with pytest.raises(SystemExit):
        run(held.use())
    assert missing(held) == "ASSIST-GRANT-MISSING" and not held.kc.offline
    lost(held)


@pytest.mark.req("SE-03")
def test_a_provider_slower_than_the_limit_leaves_the_grant(
    held: Delegated, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hangs(_: str) -> Renewed:
        await asyncio.sleep(60)
        raise AssertionError

    monkeypatch.setattr(renewal, "PROVIDER_S", 0.02)
    monkeypatch.setattr(held.exchange, "renew", hangs)
    assert missing(held) == "ASSIST-GRANT-IDP"
    monkeypatch.undo()
    assert run(held.use())


@pytest.mark.req("SE-03")
def test_a_wrong_address_of_the_provider_leaves_the_grant(held: Delegated) -> None:
    right, held.exchange._token_url = held.exchange._token_url, "http://kc:port/token"
    assert missing(held) == "ASSIST-GRANT-IDP"
    held.exchange._token_url = right
    assert run(held.use())


@pytest.mark.req("SE-03", "OP-05")
def test_a_backup_from_before_the_last_renewal_counts_as_lost(held: Delegated) -> None:
    rows = copy.deepcopy(held.store.rows)
    assert run(held.use())
    held.store.rows = rows  # restored
    assert missing(held) == "ASSIST-GRANT-MISSING"
    lost(held)


@pytest.mark.req("SE-03", "NF-07")
def test_a_withdrawal_ends_the_newest_token(held: Delegated) -> None:
    run(held.use())
    run(held.use())
    run(held.withdraw())
    assert not held.kc.offline
    lost(held)


@pytest.mark.req("SE-03")
def test_a_withdrawal_during_a_renewal_waits_and_ends_the_new_token(held: Delegated) -> None:
    async def go() -> None:
        await asyncio.gather(held.use(), held.withdraw(), return_exceptions=True)

    run(go())
    assert not held.kc.offline
    lost(held)


@pytest.mark.req("SE-03", "DS-03")
def test_a_grant_erased_during_the_renewal_leaves_no_session(held: Delegated) -> None:
    held.kc.after = held.store.rows.clear
    assert missing(held) == "ASSIST-GRANT-MISSING"
    assert not held.kc.offline


@pytest.mark.req("SE-03")
def test_a_cancelled_request_still_stores_the_token(held: Delegated) -> None:
    async def go() -> None:
        task: asyncio.Task[str] | None = None

        def cancel() -> None:
            assert task is not None
            task.cancel()

        held.kc.after = cancel
        task = asyncio.ensure_future(held.use())
        with pytest.raises(asyncio.CancelledError):
            await task
        held.kc.after = None
        async with held.store.locked("anna"):  # the renewal has finished
            assert [await held.stored()] == list(held.kc.offline)

    run(go())
    assert run(held.use())


@pytest.mark.req("SE-04")
def test_a_renewal_shows_no_token() -> None:
    assert "secret" not in repr(Renewed("secret-access", "secret-offline"))


@pytest.mark.req("SE-03")
@pytest.mark.parametrize("same_browser", [True, False])
def test_a_grant_given_again_works_and_is_the_only_one(held: Delegated, same_browser: bool) -> None:
    before = set(held.kc.sessions.values())
    if not same_browser:
        held.kc.browsers.clear()
    run(held.grant())
    assert run(held.use()) and run(held.use())
    alive = {held.kc.sessions[t] for t in held.kc.offline}
    assert len(alive) == 1 and (alive == before) is same_browser


def test_a_token_that_names_no_session_has_none() -> None:
    assert [renewal.session_of(t) for t in ("opaque", "a.b.c", "a.W10.c", "a.e30.c")] == [None] * 4
