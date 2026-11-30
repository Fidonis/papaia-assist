"""Delegations of assist-gate in the live development database (ADR 0039).

Only the gate's role reads the table; revoking a purpose keeps the other,
the last one leaves the row without its sealed token.
"""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest

from app.auth.delegations import GateDelegations
from app.auth.sealed import SealedStore
from app.db.delegations import DbDelegationStore

from .test_db_live import HOST, PORT, _as, run

pytestmark = pytest.mark.live


class Provider:
    def __init__(self) -> None:
        self.ended: list[str] = []

    async def redeem_claims(self, code: str, verifier: str, uri: str) -> tuple[dict[str, Any], str]:
        import time  # noqa: PLC0415

        return {"sub": "anna", "auth_time": time.time()}, "offline-live-1"

    async def end(self, offline: str) -> None:
        self.ended.append(offline)


@pytest.mark.req("SE-03", "SE-04")
def test_a_delegation_lives_in_the_gates_table_and_is_revoked_per_purpose() -> None:
    async def body(db: str) -> None:
        dsn = f"postgresql://assist_gate:dev-only-db@{HOST}:{PORT}/{db}"
        provider = Provider()
        gate = GateDelegations(DbDelegationStore(dsn), SealedStore.with_new_master_key(), provider)
        d = await gate.grant(
            "anna",
            "c",
            "v",
            "https://a.example.org/cb",
            purposes=frozenset({"assist.event", "assist.tools"}),
            max_days=180,
        )
        assert await gate.revoke("anna", d.id, "assist.tools")
        assert await gate.offline("anna", "assist.event") == "offline-live-1"
        assert await gate.revoke("anna", d.id, "assist.event")
        assert provider.ended == ["offline-live-1"] and await gate.list("anna") == []
        con = await _as(db, "assist_gate")
        try:
            row = await con.fetchrow("SELECT * FROM assist.delegations WHERE id = $1", d.id)
            assert row["revoked_at"] is not None and row["ciphertext"] is None
        finally:
            await con.close()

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
