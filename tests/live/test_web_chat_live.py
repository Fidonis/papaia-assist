"""The chat window's conversation against the development database (ADR 0020)."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.db.web_chat import KEEP, DbWebChat

pytestmark = pytest.mark.live

DSN = "postgresql://assist_api:dev-only-db@127.0.0.1:56432/assist"


@pytest.mark.req("AR-08", "NF-09")
def test_lines_are_kept_per_person_once_and_bounded() -> None:
    chat = DbWebChat(DSN)
    anna, ben = f"anna-{uuid.uuid4().hex[:6]}", f"ben-{uuid.uuid4().hex[:6]}"

    async def run() -> None:
        first = await chat.add(anna, "person", "Hallo", f"{anna}-1")
        assert first is not None
        assert await chat.add(anna, "person", "Hallo", f"{anna}-1") is None  # repeat
        await chat.add(ben, "person", "Moin", f"{ben}-1")
        assert [ln.text for ln in await chat.lines(anna)] == ["Hallo"]
        for i in range(KEEP + 5):
            await chat.add(anna, "assistant", f"z{i}", f"{anna}-z{i}")
        kept = await chat.lines(anna)
        assert len(kept) == KEEP and kept[-1].text == f"z{KEEP + 4}"
        await chat.set_waiting(anna, on=True)
        assert await chat.waiting(anna) and not await chat.waiting(ben)
        await chat.set_waiting(anna, on=False)
        assert not await chat.waiting(anna)

    asyncio.run(run())
