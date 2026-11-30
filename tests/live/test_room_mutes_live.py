"""Room mutes survive a restart (FA-03): stored in assist-db."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.db.mutes import DbMutes

pytestmark = pytest.mark.live

DSN = "postgresql://assist_core:dev-only-db@127.0.0.1:56432/assist"


@pytest.mark.req("FA-03")
def test_a_mute_is_stored_and_lifted() -> None:
    room = f"!{uuid.uuid4().hex}:example.test"

    async def go() -> tuple[bool, bool, bool]:
        m = DbMutes(DSN)
        before = await m.muted("vera", "matrix", room)
        await m.set("vera", "matrix", room, on=True)
        during = await DbMutes(DSN).muted("vera", "matrix", room)  # a new process
        await m.set("vera", "matrix", room, on=False)
        return before, during, await m.muted("vera", "matrix", room)

    assert asyncio.run(go()) == (False, True, False)
