"""Shared state of assist-api and assist-core in assist-db (ADR 0019).

Each side connects with its own role, as in the profile.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import asyncpg
import pytest

from app.core.memory import MemoryEntry
from app.core.shared import ACTION, READ
from app.db.shared import DbShared

pytestmark = pytest.mark.live

DB = "postgresql://{}:dev-only-db@127.0.0.1:56432/assist"
API, CORE = DB.format("assist_api"), DB.format("assist_core")


def _entry(person: str) -> MemoryEntry:
    return MemoryEntry(
        owner=person,
        content="Antworten bitte kurz",
        kind="preference",
        origin_room="!dm:example.test",
        origin_message="$m1",
        origin_at=1_763_000_000,
        label="persoenlich",
        confirmed=True,
        expires_at=None,
        derived=False,
    )


@pytest.mark.req("FA-77", "AR-10")
def test_settings_written_by_the_page_are_read_by_the_turn() -> None:
    person = f"p-{uuid.uuid4().hex}"

    async def go() -> object:
        api, core = DbShared(API, actor="assist-api"), DbShared(CORE, actor="assist-core")
        before = await core.settings(person)
        await api.save_settings(person, {"levels": {"mail.draft": 2}, "learning_mode": "ask"})
        await api.save_settings(person, {"levels": {"mail.draft": 1}, "learning_mode": "off"})
        return before, await core.settings(person)

    assert asyncio.run(go()) == (None, {"levels": {"mail.draft": 1}, "learning_mode": "off"})


@pytest.mark.req("FA-76", "SE-52")
def test_reads_and_actions_of_a_turn_appear_for_the_page_without_content() -> None:
    person = f"p-{uuid.uuid4().hex}"

    async def go() -> tuple[list[dict[str, Any]], list[dict[str, str]], list[str]]:
        api, core = DbShared(API, actor="assist-api"), DbShared(CORE, actor="assist-core")
        await core.record(person, READ, {"day": "2026-11-18", "source": "mail"})
        await core.record(person, READ, {"day": "2026-11-18", "source": "mail"})
        await core.record(person, ACTION, {"action": "mail.draft", "origin": "chat"})
        con = await asyncpg.connect(API)
        try:
            rows = await con.fetch(
                "SELECT actor, detail FROM assist.governance WHERE object = $1", person
            )
        finally:
            await con.close()
        details = [json.dumps(json.loads(r["detail"])) for r in rows]
        assert {r["actor"] for r in rows} == {"assist-core"}
        return await api.reads(person), await api.actions(person), details

    reads, actions, details = asyncio.run(go())
    assert reads == [{"day": "2026-11-18", "sources": ["mail"]}]
    assert [(a["action"], a["origin"]) for a in actions] == [("mail.draft", "chat")]
    assert all(len(d) < 200 for d in details)  # facts only, no content


@pytest.mark.req("FA-52", "AR-10", "FA-50")
def test_memory_stored_by_the_turn_is_seen_and_deleted_on_the_page() -> None:
    anna, ben = f"p-{uuid.uuid4().hex}", f"p-{uuid.uuid4().hex}"

    async def go() -> tuple[object, ...]:
        api, core = DbShared(API, actor="assist-api"), DbShared(CORE, actor="assist-core")
        eid = await core.remember(_entry(anna))
        seen = [e.content for _, e in await api.memory(anna)]
        other = await api.memory(ben)
        with pytest.raises(KeyError):
            await api.forget(ben, eid)  # another person cannot delete it
        await api.forget(anna, eid)
        return seen, other, await core.memory(anna)

    assert asyncio.run(go()) == (["Antworten bitte kurz"], [], [])
