"""Delegations of assist-gate in the live development database (ADR 0039).

Only the gate's role reads the table; revoking a purpose keeps the other,
the last one leaves the row without its sealed token.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import asyncpg
import pytest
from standins.keycloak import offline_token

from app.auth import renewal
from app.auth.delegations import WORDING, GateDelegations
from app.auth.registry_grant import REGISTRY, RegistryGrants
from app.auth.renewal import GrantEndedError, GrantMissingError, Renewed
from app.auth.sealed import SealedStore
from app.db import grant_lock
from app.db.delegations import DbDelegationStore
from app.db.grant_lock import Pools
from app.db.registry_grants import DbGrantStore

from .test_db_live import HOST, PORT, _as, run

pytestmark = pytest.mark.live
LOCK = "SELECT pg_advisory_lock(hashtextextended($1, 0))"


class Provider:
    """As the core's realm: every token is good for one renewal; a second ends the session."""

    def __init__(self) -> None:
        self.ended: list[str] = []
        self.newest: str | None = "offline-live-1"
        self.presented: list[str] = []
        self.at_once = self.most = 0

    async def redeem_claims(self, code: str, verifier: str, uri: str) -> tuple[dict[str, Any], str]:
        return {"sub": "anna", "auth_time": time.time()}, "offline-live-1"

    async def renew(self, offline: str) -> Renewed:
        self.at_once += 1
        self.most = max(self.most, self.at_once)
        try:
            await asyncio.sleep(0.02)  # long enough for the others to arrive
            self.presented.append(offline)
            if offline != self.newest:
                self.newest = None
                raise GrantEndedError("used up")
            self.newest = f"offline-live-{len(self.presented) + 1}"
            return Renewed("access", self.newest)
        finally:
            self.at_once -= 1

    async def end(self, offline: str) -> None:
        self.ended.append(offline)


@pytest.mark.req("SE-03", "SE-04")
def test_a_delegation_lives_in_the_gates_table_and_is_revoked_per_purpose() -> None:
    async def body(db: str) -> None:
        dsn = f"postgresql://assist_gate:dev-only-db@{HOST}:{PORT}/{db}"
        provider = Provider()
        gate = GateDelegations(
            DbDelegationStore(Pools(dsn)), SealedStore.with_new_master_key(), provider
        )
        d = await gate.grant(
            "anna",
            "c",
            "v",
            "https://a.example.org/cb",
            purposes=frozenset({"assist.event", "assist.tools"}),
            max_days=180,
        )
        assert await gate.revoke("anna", d.id, "assist.tools")
        [before] = await gate.list("anna")
        assert await gate.subject("anna", "assist.event") == "access"
        [kept] = await gate.list("anna")
        assert kept.last_redeemed_at is not None
        for name in ("id", "granted_at", "expires_at", "purposes"):
            assert getattr(kept, name) == getattr(before, name)
        assert await gate.revoke("anna", d.id, "assist.event")
        assert provider.ended == ["offline-live-2"] and await gate.list("anna") == []
        con = await _as(db, "assist_gate")
        try:
            row = await con.fetchrow("SELECT * FROM assist.delegations WHERE id = $1", d.id)
            assert row["revoked_at"] is not None and row["ciphertext"] is None
        finally:
            await con.close()

    run(body)


async def _granted(gate: GateDelegations, purpose: str = "assist.event") -> str:
    d = await gate.grant(
        "anna",
        "c",
        "v",
        "https://a.example.org/cb",
        purposes=frozenset({purpose}),
        max_days=180,
    )
    return d.id


@pytest.mark.req("SE-03", "NF-07")
def test_two_processes_of_the_gate_renew_one_after_the_other() -> None:
    async def body(db: str) -> None:
        dsn = f"postgresql://assist_gate:dev-only-db@{HOST}:{PORT}/{db}"
        provider, sealed = Provider(), SealedStore.with_new_master_key()
        # Each with its own pool and its own locks, as two processes have them.
        gates = [GateDelegations(DbDelegationStore(Pools(dsn)), sealed, provider) for _ in range(3)]
        await _granted(gates[0])
        got = await asyncio.gather(
            *(gates[n % 3].subject("anna", "assist.event") for n in range(12))
        )
        assert got == ["access"] * 12
        assert provider.most == 1 and len(set(provider.presented)) == 12  # noqa: PLR2004
        [row] = await gates[1].list("anna")
        assert await gates[1].sessions.open(row.held()) == provider.newest

        # The same for the grant of the registry; its end cannot be moved.
        stores = [DbGrantStore(Pools(dsn)) for _ in range(2)]
        con = await _as(db, "assist_gate")
        other: Any = Provider()
        try:
            grants = [RegistryGrants(s, sealed, other, window_s=3600) for s in stores]
            await grants[0].keep("anna", "offline-live-1")
            ends = "SELECT expires_at FROM assist.sealed_grants WHERE person = 'anna'"
            until = await con.fetchval(ends)
            used = await asyncio.gather(*(grants[n % 2]._subject("anna") for n in range(8)))
            assert [u and u[0] for u in used] == ["access"] * 8
            assert other.most == 1 and len(set(other.presented)) == 8  # noqa: PLR2004
            assert await con.fetchval(ends) == until
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await con.execute("UPDATE assist.sealed_grants SET expires_at = now()")
            await grants[1].revoke("anna")
            assert other.ended == [other.newest]
            assert await grants[0].store.get("anna", REGISTRY) is None
        finally:
            await con.close()
            for s in stores:
                await s.pools.close()

    run(body)


@pytest.mark.req("SE-03")
def test_a_process_that_dies_gives_its_lock_back() -> None:
    async def body(db: str) -> None:
        dsn = f"postgresql://assist_gate:dev-only-db@{HOST}:{PORT}/{db}"
        provider, sealed = Provider(), SealedStore.with_new_master_key()
        gate = GateDelegations(DbDelegationStore(Pools(dsn)), sealed, provider)
        await _granted(gate)
        dying = await _as(db, "assist_gate")
        await dying.execute(LOCK, "grants:anna")
        waiting = asyncio.ensure_future(gate.subject("anna", "assist.event"))
        await asyncio.sleep(0.2)
        assert not waiting.done()
        dying.terminate()
        assert await waiting == "access"

    run(body)


@pytest.mark.req("SE-03", "NF-07")
def test_a_provider_that_hangs_holds_up_nobody_else(monkeypatch: pytest.MonkeyPatch) -> None:
    async def body(db: str) -> None:
        class Hangs(Provider):
            async def renew(self, offline: str) -> Renewed:
                await asyncio.sleep(60)
                raise AssertionError

            async def redeem_claims(self, code: str, verifier: str, uri: str) -> Any:
                return {"sub": code, "auth_time": time.time()}, f"offline-{code}"

        monkeypatch.setattr(renewal, "PROVIDER_S", 3.0)
        monkeypatch.setattr(grant_lock, "WAIT_S", 1.0)
        dsn = f"postgresql://assist_gate:dev-only-db@{HOST}:{PORT}/{db}"
        store, sealed = DbDelegationStore(Pools(dsn)), SealedStore.with_new_master_key()
        gate, other = (
            GateDelegations(s, sealed, Hangs()) for s in (store, DbDelegationStore(Pools(dsn)))
        )
        ids = {}
        for person in [f"p{n}" for n in range(8)] + ["anna"]:
            ids[person] = (
                await gate.grant(
                    person, person, "v", "u", purposes=frozenset({"assist.event"}), max_days=30
                )
            ).id
        busy = [asyncio.ensure_future(gate.subject(f"p{n}", "assist.event")) for n in range(8)]
        await asyncio.sleep(0.3)  # four of them hold every connection for renewals
        start = time.monotonic()
        assert len(await gate.list("anna")) == 1
        assert await gate.revoke("anna", ids["anna"])
        assert time.monotonic() - start < 0.5  # noqa: PLR2004
        # A second process that waits for one of them is told to try later.
        with pytest.raises(GrantMissingError) as exc:
            await other.subject("p0", "assist.event")
        assert exc.value.code == "ASSIST-GRANT-IDP"
        for result in await asyncio.gather(*busy, return_exceptions=True):
            assert isinstance(result, GrantMissingError) and result.code == "ASSIST-GRANT-IDP"
        assert all([len(await gate.list(f"p{n}")) == 1 for n in range(8)])

    run(body)


@pytest.mark.req("SE-03", "NF-07")
def test_the_last_of_both_tables_ends_the_session_across_processes() -> None:
    async def body(db: str) -> None:
        dsn = f"postgresql://assist_gate:dev-only-db@{HOST}:{PORT}/{db}"
        sealed = SealedStore.with_new_master_key()
        for _ in range(5):
            provider: Any = Provider()
            provider.newest = offline_token("one browser")

            async def redeem(code: str, *_: str) -> Any:
                return {"sub": "anna", "auth_time": time.time()}, provider.newest  # noqa: B023

            provider.redeem_claims = redeem
            here, there = Pools(dsn), Pools(dsn)
            gate = GateDelegations(DbDelegationStore(here), sealed, provider)
            other = RegistryGrants(DbGrantStore(there), sealed, provider)
            did = await _granted(gate)
            await other.keep("anna", provider.newest)
            assert await gate.revoke("anna", did) and provider.ended == []
            did = await _granted(gate)
            await asyncio.gather(gate.revoke("anna", did), other.revoke("anna"))
            assert len(provider.ended) == 1

            # Whoever left: one session, both rows, one call.
            await _granted(gate)
            await other.keep("anna", provider.newest)
            await other.leave("anna")
            assert len(provider.ended) == 2  # noqa: PLR2004
            assert await gate.list("anna") == [] and not await other.granted("anna")
            await here.close()
            await there.close()

    run(body)


@pytest.mark.req("SE-03", "NF-07")
def test_tools_take_the_delegation_only_of_a_person_without_a_registry_grant() -> None:
    async def body(db: str) -> None:
        dsn = f"postgresql://assist_gate:dev-only-db@{HOST}:{PORT}/{db}"
        pools, sealed = Pools(dsn), SealedStore.with_new_master_key()
        delegations = GateDelegations(DbDelegationStore(pools), sealed, Provider())
        other: Any = Provider()
        grants = RegistryGrants(DbGrantStore(pools), sealed, other, delegations=delegations)
        con = await _as(db, "assist_gate")
        try:
            await _granted(delegations, "assist.tools")
            [row] = await delegations.list("anna")
            assert row.wording == WORDING
            assert await grants._stands("anna", "flow", row.id)
            assert not await grants._stands("anna", REGISTRY, row.id)
            assert await delegations.redeem("anna", "assist.tools") == ("access", row.id)

            await grants.keep("anna", "offline-live-1")
            assert not await grants._stands("anna", "flow", row.id)
            registry = await grants._subject("anna")
            assert registry and await grants._stands("anna", "flow", registry[1])
            await grants.revoke("anna")  # the row goes, its end is noted
            assert not await grants._stands("anna", "flow", row.id)
            noted = await con.fetch("SELECT person, revoked_by FROM assist.grant_revocations")
            assert [tuple(r) for r in noted] == [("anna", "anna")]

            # A row of 0.1.0 has the older text and is none for a tool.
            assert await delegations.serves("anna", row.id, "assist.tools")
            await con.execute("UPDATE assist.delegations SET wording = 1")
            assert not await delegations.serves("anna", row.id, "assist.tools")
        finally:
            await con.close()
            await pools.close()

    run(body)


@pytest.mark.req("AR-08")
@pytest.mark.parametrize("role", ["assist_api", "assist_core", "assist_reader"])
def test_only_the_gate_reads_delegations(role: str) -> None:
    async def body(db: str) -> None:
        con = await _as(db, role)
        try:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await con.fetch("SELECT * FROM assist.delegations")
        finally:
            await con.close()

    run(body)
