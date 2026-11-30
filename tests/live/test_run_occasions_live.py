"""Rules on the end of a Flow run and unread deliveries on assist-db (ASS-15-A4, ASS-42-A1).

The same contract as `tests/unit/test_run_occasions.py` and
`tests/api/test_unread_badge.py`, on the tables of migration 0038 with the
roles of the services: assist-api writes, the due service fires the job.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from guarantee.test_db_live import HOST, OWNER, PORT, run

from app.core import run_occasions as runs
from app.core.flow_notice import Notice
from app.core.reminders import Job, deliver
from app.db.erasure import DbRestored
from app.db.reminders import DbReminders, DbTimerJobs
from app.db.web_chat import DbWebChat

pytestmark = pytest.mark.live

BERLIN = ZoneInfo("Europe/Berlin")
ANNA = "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"
BEN = "0b9d6c1e-52aa-4c59-8f0e-2f6a9d3c1e77"


async def _free(owner: str) -> bool:
    del owner
    return False


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


def _ended(person: str, run: str, kind: str = "completed") -> Notice:
    return Notice("flow-notification-1", person, "Ablauf", "", kind, "info", run)


@pytest.mark.req("FA-61", "AR-10")
def test_the_end_of_the_run_gives_exactly_one_reminder_on_assist_db() -> None:
    async def body(db: str) -> None:
        store, chat = DbReminders(_dsn(db, "assist_api")), DbWebChat(_dsn(db, "assist_api"))
        now = datetime.now(UTC).replace(microsecond=0)
        card = runs.propose("Angebot nachfassen", "4711", lang="de")
        assert isinstance(card, runs.RunCard)
        mine = await runs.create(store, ANNA, card, now=now, zone=BERLIN)
        bens = await runs.create(store, BEN, card, now=now, zone=BERLIN)
        timer = DbTimerJobs(_dsn(db, "assist_timer"))

        async def send(job: Job) -> bool:
            return await deliver(store, chat, job, now=now, stopped=_free) != "early"

        # Nothing polls: no job before the notice.
        assert await timer.fire_due(now + timedelta(days=1), send) == 0
        assert await runs.notice_arrived(store, _ended(ANNA, "4712"), now=now) == []
        assert await runs.notice_arrived(store, _ended(ANNA, "4711", "step"), now=now) == []
        assert await runs.notice_arrived(store, _ended(ANNA, "4711"), now=now) == [mine.id]
        assert await runs.notice_arrived(store, _ended(ANNA, "4711"), now=now) == []
        assert await timer.fire_due(now + timedelta(seconds=1), send) == 1
        [line] = await chat.lines(ANNA)
        assert line.text == "Erinnerung: Angebot nachfassen\nVerweis: Lauf 4711 in Flow"
        assert await chat.lines(BEN) == []
        [r] = await store.listing(ANNA)
        assert r.state == "zugestellt" and r.refs == (runs.reference("4711"),)
        [b] = await store.listing(BEN)
        assert b.id == bens.id and b.state == "geplant"
        # The window's read mark: one unread delivery until it was shown.
        assert await chat.unread(ANNA) == [line.seq]
        assert await chat.unread(BEN) == []
        await chat.mark_read(ANNA, line.seq)
        assert await chat.unread(ANNA) == []

    run(body)


@pytest.mark.req("FA-61")
def test_after_a_restore_a_rule_on_a_run_is_not_held() -> None:
    async def body(db: str) -> None:
        store = DbReminders(_dsn(db, "assist_api"))
        now = datetime.now(UTC).replace(microsecond=0)
        card = runs.propose("Angebot nachfassen", "4711", lang="de")
        assert isinstance(card, runs.RunCard)
        await runs.create(store, ANNA, card, now=now, zone=BERLIN)
        restored = DbRestored(f"postgresql://{OWNER[0]}:{OWNER[1]}@{HOST}:{PORT}/{db}")
        assert await restored.hold_occasions(now) == 0
        [r] = await store.listing(ANNA)
        assert r.state == "geplant"

    run(body)
