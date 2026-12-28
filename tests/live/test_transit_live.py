"""The gate's master key in the development OpenBao (SE-04; ADR 0027).

Live: OpenBao 2.4.4 of the registry's development compose on 127.0.0.1:56782
(token `dev-only-bao`, engine `transit/`). A fresh key per run.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

from app.auth.sealed import SealError
from app.auth.transit import TransitSealer

pytestmark = [pytest.mark.live, pytest.mark.stack]

BAO, TOKEN = "http://127.0.0.1:56782", "dev-only-bao"


@pytest.mark.req("SE-04")
def test_a_grant_sealed_by_openbao_opens_only_in_its_context() -> None:
    key = f"assist-gate-{uuid.uuid4().hex[:8]}"
    made = httpx.post(f"{BAO}/v1/transit/keys/{key}", headers={"X-Vault-Token": TOKEN}, timeout=5)
    assert made.status_code in (200, 204)

    async def go() -> None:
        async with httpx.AsyncClient(base_url=BAO, timeout=5) as http:
            s = TransitSealer(http, token=TOKEN, key=key)
            row = await s.seal(grant_id="g", person="anna", target="papaia-connect", secret=b"x")
            assert row.wrapped_key.startswith(b"vault:v1:")
            opened = await s.open(row, grant_id="g", person="anna", target="papaia-connect")
            assert opened == b"x"
            with pytest.raises(SealError):
                await s.open(row, grant_id="g", person="ben", target="papaia-connect")

    asyncio.run(go())
