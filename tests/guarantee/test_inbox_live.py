"""Events taken by assist-core survive its restart, and a repeat stays dropped (NF-09).

Live on the development database: the inlet of a first core instance takes
100 signed events; a second instance (the restarted process) finds all of them
open and drops a repeat of one of them.
"""

from __future__ import annotations

import time

import httpx
import pytest
from fastapi import FastAPI

from app.db.inbox import DbInbox
from app.services import main as entry

from .test_db_live import HOST, OWNER, PORT, _as, run
from .test_inlet import SECRET, event, sign

pytestmark = pytest.mark.live
SOURCE = "zulip://dev"


async def _post(app: FastAPI, eid: str, webhook: str | None = None) -> int:
    body = event(eid, SOURCE)
    headers = sign(body, wid=webhook or f"w-{eid}", ts=int(time.time()))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://core") as c:
        return (await c.post("/inlet", content=body, headers=headers)).status_code


@pytest.mark.req("NF-09")
def test_open_events_survive_a_restart_of_the_core() -> None:
    async def body(db: str) -> None:
        dsn = f"postgresql://assist_core:dev-only-db@{HOST}:{PORT}/{db}"
        first = entry.core_app(DbInbox(dsn), secrets={SOURCE: SECRET})
        for i in range(100):
            assert await _post(first, f"e{i}") == 202  # noqa: PLR2004
        restarted = DbInbox(dsn)  # the process starts again: no memory of the first
        second = entry.core_app(restarted, secrets={SOURCE: SECRET})
        assert len(await restarted.pending()) == 100  # noqa: PLR2004
        assert await _post(second, "e7", webhook="w-again") == 202  # noqa: PLR2004
        assert len(await restarted.pending()) == 100  # repeat dropped  # noqa: PLR2004
        await restarted.done(SOURCE, "e7")
        assert len(await restarted.pending()) == 99  # noqa: PLR2004

    run(body)


@pytest.mark.req("NF-09", "DS-08")
def test_a_handled_event_keeps_no_content() -> None:
    async def body(db: str) -> None:
        dsn = f"postgresql://assist_core:dev-only-db@{HOST}:{PORT}/{db}"
        app = entry.core_app(DbInbox(dsn), secrets={SOURCE: SECRET})
        assert await _post(app, "e1") == 202  # noqa: PLR2004
        await DbInbox(dsn).done(SOURCE, "e1")
        owner = await _as(db, OWNER[0])
        try:
            assert await owner.fetchval("SELECT body FROM assist.inbox WHERE id = 'e1'") == "{}"
        finally:
            await owner.close()

    run(body)
