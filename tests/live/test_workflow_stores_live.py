"""Releases and drafts of workflow starts in assist-db (ADR 0029).

Needs the development database with the migrations applied (`make dev-up`).
"""

from __future__ import annotations

import asyncio
import time
import uuid

import asyncpg
import pytest

from app.core.workflow_start import Draft
from app.db.workflows import DbDrafts, DbReleases

pytestmark = pytest.mark.live

GATE_DSN = "postgresql://assist_gate:dev-only-db@127.0.0.1:56432/assist"
CORE_DSN = "postgresql://assist_core:dev-only-db@127.0.0.1:56432/assist"
API_DSN = "postgresql://assist_api:dev-only-db@127.0.0.1:56432/assist"


@pytest.mark.req("SE-21")
def test_a_release_is_stored_and_enters_the_governance_chain() -> None:
    name = f"wf-{uuid.uuid4().hex[:8]}"

    async def go() -> tuple[str | None, str | None, bool, list[str]]:
        r = DbReleases(GATE_DSN)
        await r.put(name, "sha256:a", "adam")
        first = (await r.pins()).get(name)
        await r.put(name, "sha256:b", "adam")  # released again after a change
        second = (await DbReleases(GATE_DSN).pins()).get(name)
        await r.delete(name, "adam")
        gone = name not in await r.pins()
        api = await asyncpg.connect(API_DSN)
        try:
            rows = await api.fetch(
                "SELECT action FROM assist.governance WHERE object = $1 ORDER BY seq", name
            )
        finally:
            await api.close()
        return first, second, gone, [str(x["action"]) for x in rows]

    first, second, gone, actions = asyncio.run(go())
    assert (first, second, gone) == ("sha256:a", "sha256:b", True)
    assert actions == ["workflow.released", "workflow.released", "workflow.withdrawn"]


@pytest.mark.req("SE-22", "AR-08")
def test_a_draft_is_kept_until_its_end_and_only_the_core_reads_it() -> None:
    room = f"!{uuid.uuid4().hex}:example.test"
    live = Draft(workflow="w", pin="p", key="k", awaiting="menge", expires=time.time() + 60)

    async def go() -> tuple[Draft | None, Draft | None, Draft | None, bool]:
        d = DbDrafts(CORE_DSN)
        await d.put("vera", room, live)
        kept = await DbDrafts(CORE_DSN).get("vera", room)  # a new process
        await d.put("vera", room, Draft(workflow="w", expires=time.time() - 1))
        ended = await d.get("vera", room)
        await d.put("vera", room, None)
        gate = await asyncpg.connect(GATE_DSN)
        try:
            await gate.fetch("SELECT 1 FROM assist.workflow_drafts LIMIT 1")
            refused = False
        except asyncpg.InsufficientPrivilegeError:
            refused = True
        finally:
            await gate.close()
        return kept, ended, await d.get("vera", room), refused

    kept, ended, gone, refused = asyncio.run(go())
    assert kept == live and ended is None and gone is None and refused
