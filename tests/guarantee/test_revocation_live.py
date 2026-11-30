"""Revocation over the database reaches the gate (NF-07, SE-03) on the live development database.

The person revokes through assist-api; the gate reads the revocation with its
own role, refuses the credential and removes the sealed row.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from app.db.revocations import DbRevocations

from .test_db_live import _as, run

pytestmark = pytest.mark.live
LIMIT_S = 300


@pytest.mark.req("NF-07", "SE-03")
@pytest.mark.sector("E-14", "G-11")
def test_revocation_reaches_the_gate_within_the_limit() -> None:
    async def body(db: str) -> None:
        api, gate = await _as(db, "assist_api"), await _as(db, "assist_gate")
        try:
            await gate.execute(
                "INSERT INTO assist.sealed_grants VALUES ('g-1', 'anna', 'mail', '\\x00',"
                " '\\x00', '\\x00', '\\x00', 1)"
            )
            person = DbRevocations(api)
            reader = DbRevocations(gate, refresh_s=5.0)
            assert [g["grant_id"] for g in await person.grants_of("anna")] == ["g-1"]
            assert not await reader.is_revoked("g-1")
            with pytest.raises(PermissionError):
                await person.revoke("g-1", by="ben")
            t0 = time.monotonic()
            await person.revoke("g-1", by="anna")
            while not await reader.is_revoked("g-1"):
                assert time.monotonic() - t0 < LIMIT_S
                await asyncio.sleep(0.1)
            assert time.monotonic() - t0 < 5.0 + 1.0
            await reader.purge()
            assert await gate.fetchval("SELECT count(*) FROM assist.sealed_grants") == 0
            kinds = await api.fetch("SELECT action FROM assist.governance ORDER BY seq")
            assert [k["action"] for k in kinds] == ["grant.revoked"]
            with pytest.raises(Exception, match="permission denied"):
                await api.fetchval("SELECT ciphertext FROM assist.sealed_grants")
        finally:
            await api.close()
            await gate.close()

    run(body)
