"""`assist-timer`: the one due service of the assistant (F-ASS-14, KE-03, E-03; ADR 0041).

Every 15 s it takes the open jobs whose time has come and sends one signed
event `{job_id, kind, due_at}` per job to `POST /internal/due` of assist-api.
It marks a job only after assist-api took it; anything else (refused,
unreachable, no answer) leaves the job for the next round, and assist-api
delivers a repeat no second time. The service holds no token, no client secret
and no model key, and refuses to start with one in its environment.

This module is the only one the repository check allows to wait in a loop
(`tests/repo/test_no_scheduler.py`).
"""

from __future__ import annotations

import asyncio
import logging
import ssl
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import asyncpg
import httpx

from app.core import due_event
from app.core.now import clock_from_env
from app.core.reminders import Job, TimerJobs

POLL_S = 15
# Touched after every round; the health check of the container reads its age.
ALIVE = Path("/tmp/assist-timer.alive")  # noqa: S108
# What the due service must never hold (ASS-14-A5, KE-03).
FORBIDDEN = (
    "ASSIST_LITELLM_KEY",
    "ASSIST_LITELLM_URL",
    "PAPAIA_MODEL_KEY",
    "ASSIST_WEB_CLIENT_KEY_FILE",
    "ASSIST_GATE_CLIENT_KEY_FILE",
    "ASSIST_GATE_API_SECRET",
    "ASSIST_GATE_CORE_SECRET",
    "ASSIST_INLET_SECRET",
)
_log = logging.getLogger("papaia.assist.timer")

Post = Callable[[bytes, Mapping[str, str]], Awaitable[int]]


@dataclass(frozen=True)
class TimerSettings:
    dsn: str
    api_url: str
    secret: bytes
    clock: Callable[[], datetime]


def settings(env: Mapping[str, str]) -> TimerSettings:
    held = [name for name in FORBIDDEN if env.get(name)]
    if held:
        raise SystemExit(f"assist-timer holds no key or client secret: {', '.join(held)}")
    dsn, url = env.get("ASSIST_DB_DSN", ""), env.get("ASSIST_DUE_URL", "")
    raw = env.get("ASSIST_DUE_SECRET", "")
    needed = {"ASSIST_DB_DSN": dsn, "ASSIST_DUE_URL": url, "ASSIST_DUE_SECRET": raw}
    for name, value in needed.items():
        if not value:
            raise SystemExit(f"{name} must be set")
    try:
        secret = due_event.secret_of(raw)
    except ValueError as exc:
        raise SystemExit(f"ASSIST_DUE_SECRET: {exc}") from None
    return TimerSettings(dsn, url.rstrip("/"), secret, clock_from_env(env))


async def run_once(jobs: TimerJobs, post: Post, *, secret: bytes, now: datetime) -> int:
    """One round: send every due job once; the number of jobs assist-api took."""

    async def send(job: Job) -> bool:
        body = due_event.encode(job)
        headers = due_event.sign(secret, body, now=now.timestamp(), webhook_id=uuid.uuid4().hex)
        try:
            status = await post(body, headers)
        except httpx.HTTPError as exc:
            _log.warning("assist-api not reached: %s", type(exc).__name__)
            return False
        if not 200 <= status < 300:  # noqa: PLR2004
            _log.warning("assist-api did not take a due event: status %s", status)
            return False
        return True

    return await jobs.fire_due(now, send)


async def _serve(s: TimerSettings, verify: ssl.SSLContext | bool) -> None:
    from app.db.reminders import DbTimerJobs  # noqa: PLC0415

    jobs = DbTimerJobs(s.dsn)
    async with httpx.AsyncClient(base_url=s.api_url, timeout=10, verify=verify) as client:

        async def post(body: bytes, headers: Mapping[str, str]) -> int:
            r = await client.post(due_event.PATH, content=body, headers=dict(headers))
            return r.status_code

        while True:
            try:
                taken = await run_once(jobs, post, secret=s.secret, now=s.clock())
                if taken:
                    _log.info("due events taken: %d", taken)
                # A few bytes on the tmpfs; no reason to leave the loop for it.
                ALIVE.touch()  # noqa: ASYNC240
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
                # The database is away; the next round tries again.
                _log.warning("assist-db not reached: %s", type(exc).__name__)
            await asyncio.sleep(POLL_S)


def serve(env: Mapping[str, str], *, verify: ssl.SSLContext | bool = True) -> int:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_serve(settings(env), verify))
    return 0
