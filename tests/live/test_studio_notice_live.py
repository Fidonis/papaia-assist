"""Notices of papaia Studio in assist-db: once per module, journalled, undone (ADR 0069).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import json

import pytest
from guarantee.test_db_live import OWNER, _as, run

from app.db.export import export_person
from app.db.migrate import downgrade, migrations
from app.db.web_chat import DbWebChat

from .test_flow_notice_live import FACTS, _dsn

pytestmark = pytest.mark.live

STUDIO = {"delivery": "notice-1", "kind": "app_shared", "link": "shown"}


@pytest.mark.req("NF-09", "SE-52", "DS-08")
def test_a_studio_notice_is_kept_once_beside_a_flow_notice_of_the_same_id() -> None:
    async def body(db: str) -> None:
        chat = DbWebChat(_dsn(db))
        await chat.add("anna", "person", "Hallo", "k1")
        link = "https://studio.example.org/apps/a1/run"
        line = await chat.notice("anna", "App ansehen", link, "notice-1", STUDIO, origin="studio")
        assert line is not None and line.key == "studio:notice-1"
        again = await chat.notice("anna", "App ansehen", link, "notice-1", STUDIO, origin="studio")
        assert again is None
        # The same id from Flow is another delivery.
        assert await chat.notice("anna", "Angebot", "", "notice-1", FACTS) is not None
        assert [ln.key for ln in await chat.lines("anna")] == [
            "k1",
            "studio:notice-1",
            "flow:notice-1",
        ]
        with pytest.raises(ValueError, match="known module"):
            await chat.notice("anna", "x", "", "notice-2", STUDIO, origin="other")
        api = await _as(db, "assist_api")
        try:
            out = (await export_person(api, caller="anna", person="anna"))["tables"]
            assert sorted((r["origin"], r["delivery"]) for r in out["flow_notices"]) == [
                ("flow", "notice-1"),
                ("studio", "notice-1"),
            ]
            [entry] = [r for r in out["governance"] if r["action"] == "studio.notice"]
            assert (entry["object"], entry["actor"], entry["detail"]) == ("anna", "studio", STUDIO)
            assert "App ansehen" not in json.dumps(out["governance"])
        finally:
            await api.close()

    run(body)


@pytest.mark.req("OP-06")
def test_the_step_back_removes_studio_notices_and_keeps_those_of_flow() -> None:
    async def body(db: str) -> None:
        chat = DbWebChat(_dsn(db))
        await chat.notice("anna", "Angebot", "", "notice-1", FACTS)
        await chat.notice("anna", "App", "", "notice-1", STUDIO, origin="studio")
        owner = await _as(db, OWNER[0])
        try:
            assert await downgrade(owner, to=30) == [v for v, _ in migrations() if v > 30][::-1]
            rows = await owner.fetch("SELECT key FROM assist.web_chat_lines ORDER BY seq")
            assert [r["key"] for r in rows] == ["flow:notice-1"]
            kept = await owner.fetch("SELECT * FROM assist.flow_notices")
            assert [r["delivery"] for r in kept] == ["notice-1"] and "origin" not in kept[0]
        finally:
            await owner.close()

    run(body)
