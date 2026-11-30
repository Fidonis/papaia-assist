"""Upgrade keeps the canaries (ASS-41-A2, A3; BE-12; OP-06).

Live on the development database: an installation one schema step behind with
data (memory entries, a planned reminder, a muted room) is upgraded by
`migrate`. The data is there afterwards, the reminder is delivered when it is
due, and a second run applies nothing and changes no row and no definition.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import asyncpg
import pytest

from app.core.reminders import Card, Job, create, deliver
from app.db.migrate import downgrade, migrate, migrations
from app.db.mutes import DbMutes
from app.db.reminders import DbReminders, DbTimerJobs
from app.db.web_chat import DbWebChat

from .test_db_live import HOST, OWNER, PASSWORDS, PORT, _as, _insert, _rows_as, run

pytestmark = pytest.mark.live

BERLIN = ZoneInfo("Europe/Berlin")
LATEST = max(v for v, _ in migrations())


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


async def _not_stopped(owner: str) -> bool:
    return False


async def _fingerprint(owner: asyncpg.Connection) -> dict[str, str]:
    """Every row of every table of the schema and every definition, as hashes."""
    tables = [
        r["tablename"]
        for r in await owner.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname IN ('assist', 'public')"
            " ORDER BY tablename"
        )
    ]
    out: dict[str, str] = {}
    for table in tables:
        schema = "public" if table == "assist_migrations" else "assist"
        # Names from the catalog of this test database only.
        query = f"SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) FROM {schema}.\"{table}\" t"  # noqa: E501, S608
        out[table] = await owner.fetchval(query)
    out["definitions"] = await owner.fetchval(
        "SELECT md5(string_agg(d, '|' ORDER BY d)) FROM ("
        " SELECT table_name || '.' || column_name || ':' || data_type AS d"
        "   FROM information_schema.columns WHERE table_schema = 'assist'"
        " UNION ALL SELECT conrelid::regclass::text || ':' || pg_get_constraintdef(oid)"
        "   FROM pg_constraint WHERE connamespace = 'assist'::regnamespace"
        " UNION ALL SELECT indexdef FROM pg_indexes WHERE schemaname = 'assist'"
        " UNION ALL SELECT tablename || ':' || policyname || ':' || coalesce(qual, '')"
        "   FROM pg_policies WHERE schemaname = 'assist'"
        ") s"
    )
    return out


@pytest.mark.req("OP-06")
def test_upgrade_keeps_the_canaries_and_a_second_run_changes_nothing() -> None:
    async def body(db: str) -> None:
        owner = await _as(db, OWNER[0])
        try:
            # Version N: one schema step behind the release, with data.
            assert await downgrade(owner, to=LATEST - 1) == [LATEST]
            core = await _as(db, "assist_core")
            try:
                await _insert(core, "anna", "CANARY-E1 Termine lieber vormittags")
                await _insert(core, "anna", "CANARY-E2 kurze Antworten")
            finally:
                await core.close()
            reminders = DbReminders(_dsn(db, "assist_api"))
            now = datetime.now(UTC)
            card = await create(
                reminders, "anna", "CANARY-R1 Rechnung", "in 2 Minuten", now=now, zone=BERLIN
            )
            assert isinstance(card, Card)
            mutes = DbMutes(_dsn(db, "assist_core"))
            await mutes.set("fido", "matrix-1", "!room-canary", on=True)

            # Upgrade to N+1 (ASS-41-A2): no manual step, the data is there.
            assert await migrate(owner, PASSWORDS) == [LATEST]
            core = await _as(db, "assist_core")
            try:
                kept = sorted(r["content"] for r in await _rows_as(core, "anna"))
            finally:
                await core.close()
            assert kept == ["CANARY-E1 Termine lieber vormittags", "CANARY-E2 kurze Antworten"]
            (planned,) = await reminders.active("anna")
            assert (planned.text, planned.state) == ("CANARY-R1 Rechnung", "geplant")
            assert await mutes.muted("fido", "matrix-1", "!room-canary")

            # Second run (ASS-41-A3): nothing applied, no row and no definition changed.
            before = await _fingerprint(owner)
            assert await migrate(owner, PASSWORDS) == []
            assert await _fingerprint(owner) == before

            # The planned reminder is delivered at its time, once.
            chat = DbWebChat(_dsn(db, "assist_api"))
            at = card.due_at + timedelta(seconds=1)

            async def send(job: Job) -> bool:
                return await deliver(reminders, chat, job, stopped=_not_stopped, now=at) != "early"

            timer = DbTimerJobs(_dsn(db, "assist_timer"))
            assert await timer.fire_due(at, send) == 1
            assert await timer.fire_due(at, send) == 0
            assert [ln.text for ln in await chat.lines("anna")] == [
                "Erinnerung: CANARY-R1 Rechnung"
            ]
        finally:
            await owner.close()

    run(body)
