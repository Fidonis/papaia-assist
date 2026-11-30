"""The due service `assist-timer` (F-ASS-14, ASS-14; FA-61 replaced by ADR 0041).

It holds no token and no model key: it sees jobs `{job_id, kind, due_at}`,
signs one event per job for `POST /internal/due` of assist-api and marks the
job only after assist-api took it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.channels.web import MemoryWebChat
from app.core import due_event
from app.core.now import clock_from_env
from app.core.reminders import Job, MemoryReminders, create, deliver
from app.timer.main import run_once, settings

SECRET = b"t" * 32
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)
ENV = {
    "ASSIST_DB_DSN": "postgresql://assist_timer:pw@assist-db/assist",
    "ASSIST_DUE_URL": "http://assist-api:8080",
    "ASSIST_DUE_SECRET": "t" * 32,
}


async def _free(owner: str) -> bool:
    """No stop holds; the stops themselves: tests/api/test_reminders_api.py."""
    return False


def _store_with_due() -> tuple[MemoryReminders, datetime]:
    store = MemoryReminders()
    asyncio.run(create(store, "anna", "Blumen", "in 2 Minuten", now=FRIDAY, zone=_berlin()))
    return store, FRIDAY + timedelta(minutes=2)


def _berlin() -> ZoneInfo:
    return ZoneInfo("Europe/Berlin")


@pytest.mark.req("FA-61")
def test_each_due_job_goes_out_signed_with_exactly_job_kind_and_due_time() -> None:
    store, due = _store_with_due()
    calls: list[tuple[bytes, Mapping[str, str]]] = []

    async def post(body: bytes, headers: Mapping[str, str]) -> int:
        calls.append((body, headers))
        return 200

    now = due + timedelta(seconds=5)
    assert asyncio.run(run_once(store, post, secret=SECRET, now=now)) == 1
    [(body, headers)] = calls
    assert set(json.loads(body)) == {"job_id", "kind", "due_at"}
    assert due_event.verify(SECRET, headers, body, now=now.timestamp())
    job = due_event.decode(body)
    assert job.due_at == due
    # Marked: the next round sends nothing.
    assert asyncio.run(run_once(store, post, secret=SECRET, now=now)) == 0
    assert len(calls) == 1


@pytest.mark.req("FA-61")
@pytest.mark.parametrize("status", [401, 409, 503])
def test_a_job_assist_api_did_not_take_is_sent_again_next_round(status: int) -> None:
    store, due = _store_with_due()
    answers = [status, 200]

    async def post(body: bytes, headers: Mapping[str, str]) -> int:
        return answers.pop(0)

    assert asyncio.run(run_once(store, post, secret=SECRET, now=due)) == 0
    assert asyncio.run(run_once(store, post, secret=SECRET, now=due)) == 1


@pytest.mark.req("FA-61")
def test_an_unreachable_assist_api_leaves_the_job_for_the_next_round() -> None:
    store, due = _store_with_due()

    async def down(body: bytes, headers: Mapping[str, str]) -> int:
        raise httpx.ConnectError("refused")

    assert asyncio.run(run_once(store, down, secret=SECRET, now=due)) == 0

    async def up(body: bytes, headers: Mapping[str, str]) -> int:
        return 200

    assert asyncio.run(run_once(store, up, secret=SECRET, now=due)) == 1


@pytest.mark.req("FA-61")
def test_the_timer_and_assist_api_together_deliver_once_across_a_restart() -> None:
    """The window shows the line, assist-api's answer is lost, the timer restarts."""
    store, due = _store_with_due()
    chat = MemoryWebChat()
    now = due + timedelta(seconds=20)

    async def lost(body: bytes, headers: Mapping[str, str]) -> int:
        await deliver(store, chat, due_event.decode(body), stopped=_free, now=now)
        raise httpx.ReadTimeout("answer lost")

    async def ok(body: bytes, headers: Mapping[str, str]) -> int:
        await deliver(store, chat, due_event.decode(body), stopped=_free, now=now)
        return 200

    assert asyncio.run(run_once(store, lost, secret=SECRET, now=now)) == 0
    assert asyncio.run(run_once(store, ok, secret=SECRET, now=now + timedelta(minutes=5))) == 1
    assert [ln.text for ln in asyncio.run(chat.lines("anna"))] == ["Erinnerung: Blumen"]


@pytest.mark.req("FA-61")
def test_the_settings_need_database_address_and_secret() -> None:
    s = settings(ENV)
    assert s.api_url == "http://assist-api:8080"
    assert s.secret == b"t" * 32
    for name in ENV:
        with pytest.raises(SystemExit, match=name):
            settings({k: v for k, v in ENV.items() if k != name})
    with pytest.raises(SystemExit, match="ASSIST_DUE_SECRET"):
        settings({**ENV, "ASSIST_DUE_SECRET": "short"})


@pytest.mark.req("FA-61", "SE-04")
@pytest.mark.parametrize(
    "name",
    [
        "ASSIST_LITELLM_KEY",
        "ASSIST_LITELLM_URL",
        "PAPAIA_MODEL_KEY",
        "ASSIST_WEB_CLIENT_KEY_FILE",
        "ASSIST_GATE_CLIENT_KEY_FILE",
        "ASSIST_GATE_API_SECRET",
        "ASSIST_GATE_CORE_SECRET",
        "ASSIST_INLET_SECRET",
    ],
)
def test_the_timer_does_not_start_with_a_model_key_or_a_client_key(name: str) -> None:
    # ASS-14-A5: no model key, no client key, no secret of the gate in the timer.
    with pytest.raises(SystemExit, match=name):
        settings({**ENV, name: "x"})


@pytest.mark.req("FA-61")
def test_the_test_clock_runs_from_its_start_time() -> None:
    ticks = iter([100.0, 100.0, 160.5])
    env = {"ASSIST_TEST_CLOCK": "2026-11-20T14:00:00Z"}
    clock = clock_from_env(env, monotonic=lambda: next(ticks))
    assert clock() == FRIDAY
    assert clock() == FRIDAY + timedelta(seconds=60.5)


@pytest.mark.req("FA-61")
def test_without_the_test_clock_the_clock_is_the_real_one() -> None:
    before = datetime.now(UTC)
    now = clock_from_env({})()
    assert before <= now <= datetime.now(UTC)
    assert now.tzinfo is UTC


@pytest.mark.req("FA-61")
def test_the_test_clock_stops_the_start_in_the_product_image() -> None:
    # ASS-14-A4: the image sets ASSIST_BUILD=release.
    with pytest.raises(SystemExit, match="ASSIST_TEST_CLOCK"):
        clock_from_env({"ASSIST_TEST_CLOCK": "2026-11-20T14:00:00Z", "ASSIST_BUILD": "release"})
    with pytest.raises(SystemExit, match="ASSIST_TEST_CLOCK"):
        clock_from_env({"ASSIST_TEST_CLOCK": "Freitag"})
    with pytest.raises(SystemExit, match="ASSIST_TEST_CLOCK"):
        settings({**ENV, "ASSIST_TEST_CLOCK": "2026-11-20T14:00:00Z", "ASSIST_BUILD": "release"})


@pytest.mark.req("FA-61")
def test_a_due_event_signed_by_the_timer_passes_the_check_of_assist_api() -> None:
    job = Job("a" * 32, "due", FRIDAY)
    body = due_event.encode(job)
    headers = due_event.sign(SECRET, body, now=FRIDAY.timestamp(), webhook_id="w1")
    assert headers["webhook-signature"].startswith("v1,")
    assert due_event.verify(SECRET, headers, body, now=FRIDAY.timestamp() + 299) == "w1"
    assert due_event.decode(body) == job
    with pytest.raises(due_event.DueError):
        due_event.verify(SECRET, headers, body + b" ", now=FRIDAY.timestamp())
