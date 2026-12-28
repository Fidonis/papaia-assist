"""Notices of papaia Flow in assist-db: once, journalled, exported, undone (ADR 0034).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import json

import pytest
from guarantee.test_db_live import HOST, OWNER, PORT, _as, run

from app.db.export import export_person
from app.db.migrate import downgrade, migrations
from app.db.web_chat import DbWebChat

pytestmark = pytest.mark.live

FACTS = {"delivery": "flow-notification-1", "kind": "step", "urgency": "info", "link": "shown"}


def _dsn(db: str) -> str:
    return f"postgresql://assist_api:dev-only-db@{HOST}:{PORT}/{db}"


@pytest.mark.req("NF-09", "SE-52", "DS-08", "DS-05")
def test_a_notice_is_kept_once_with_its_journal_entry_and_is_part_of_the_export() -> None:
    async def body(db: str) -> None:
        chat = DbWebChat(_dsn(db))
        await chat.add("anna", "person", "Hallo", "k1")
        link = "https://flow.example.org/notifications/812"
        line = await chat.notice("anna", "Angebot 4711", link, "flow-notification-1", FACTS)
        assert line is not None and (line.sender, line.text, line.link) == (
            "notice",
            "Angebot 4711",
            link,
        )
        assert await chat.notice("anna", "Angebot 4711", link, "flow-notification-1", FACTS) is None
        assert [(ln.sender, ln.link) for ln in await chat.lines("anna")] == [
            ("person", ""),
            ("notice", link),
        ]
        api = await _as(db, "assist_api")
        try:
            out = (await export_person(api, caller="anna", person="anna"))["tables"]
            assert [r["delivery"] for r in out["flow_notices"]] == ["flow-notification-1"]
            assert [r["body"] for r in out["web_chat_lines"]] == ["Hallo", "Angebot 4711"]
            [entry] = [r for r in out["governance"] if r["action"] == "flow.notice"]
            assert (entry["object"], entry["actor"], entry["detail"]) == ("anna", "flow", FACTS)
            assert "Angebot" not in json.dumps(out["governance"])
            other = (await export_person(api, caller="ben", person="ben"))["tables"]
            assert other["flow_notices"] == [] and other["web_chat_lines"] == []
        finally:
            await api.close()

    run(body)


@pytest.mark.req("NF-09")
def test_ids_of_shown_deliveries_are_kept_longer_than_seven_days_and_then_go() -> None:
    async def body(db: str) -> None:
        chat = DbWebChat(_dsn(db))
        owner = await _as(db, OWNER[0])
        try:
            for n in (1, 2):
                await chat.notice("anna", "Angebot", "", f"flow-notification-{n}", FACTS)
            await owner.execute(
                "UPDATE assist.flow_notices SET at = now() - interval '8 days'"
                " WHERE delivery = 'flow-notification-1'"
            )
            await owner.execute(
                "UPDATE assist.flow_notices SET at = now() - interval '31 days'"
                " WHERE delivery = 'flow-notification-2'"
            )
            assert await chat.notice("anna", "Angebot", "", "flow-notification-1", FACTS) is None
            await chat.notice("anna", "Neu", "", "flow-notification-3", FACTS)
            kept = await owner.fetch("SELECT delivery FROM assist.flow_notices ORDER BY delivery")
            assert [r["delivery"] for r in kept] == ["flow-notification-1", "flow-notification-3"]
        finally:
            await owner.close()

    run(body)


@pytest.mark.req("OP-06")
def test_the_step_back_removes_notices_and_keeps_the_conversation() -> None:
    async def body(db: str) -> None:
        chat = DbWebChat(_dsn(db))
        await chat.add("anna", "person", "Hallo", "k1")
        await chat.notice("anna", "Angebot", "", "flow-notification-1", FACTS)
        owner = await _as(db, OWNER[0])
        try:
            assert await downgrade(owner, to=14) == [v for v, _ in migrations() if v > 14][::-1]
            rows = await owner.fetch("SELECT sender, body FROM assist.web_chat_lines")
            assert [tuple(r) for r in rows] == [("person", "Hallo")]
            assert not await owner.fetchval("SELECT to_regclass('assist.flow_notices')")
        finally:
            await owner.close()

    run(body)
