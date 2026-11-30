"""Blocking a source entry in assist-db (ASS-07-A1; FA-54, ADR 0046).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import asyncio

import pytest
from guarantee.test_db_live import _drop

from app.core.content import DataClass
from app.core.memory import ACTIVE, BLOCKED, SOURCE, SourceRef
from app.db.shared import DbShared
from live.test_memory_model_live import _dsn, _entry, _fresh_at

pytestmark = pytest.mark.live


@pytest.mark.req("FA-54", "AR-10")
def test_assist_core_blocks_only_an_active_source_entry_of_its_person() -> None:
    async def body() -> None:
        db = await _fresh_at(10_000)
        try:
            core = DbShared(_dsn(db, "assist_core"), actor="assist-core")
            api = DbShared(_dsn(db, "assist_api"), actor="assist-api")
            ref = SourceRef("docs-archive", "document", "d-a", DataClass.CONFIDENTIAL)
            source = await core.remember(
                _entry(
                    "anna",
                    "MARKE-G-DA",
                    label=SOURCE,
                    source_refs=(ref,),
                    data_class=ref.data_class,
                )
            )
            personal = await core.remember(_entry("anna", "MARKE-G-P"))
            # Another person, another label, the wrong role: nothing changes.
            assert not await core.block_memory("ben", source)
            assert not await core.block_memory("anna", personal)
            with pytest.raises(Exception, match="permission denied"):
                await api.block_memory("anna", source)
            assert await core.block_memory("anna", source)
            assert not await core.block_memory("anna", source)
            states = {e.content: e.state for _, e in await core.memory("anna")}
            assert states == {"MARKE-G-DA": BLOCKED, "MARKE-G-P": ACTIVE}
        finally:
            await _drop(db)

    asyncio.run(body())
