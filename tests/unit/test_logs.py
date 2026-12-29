"""Every audit row reaches the container log of its service (ADR 0051, PLT-25).

Each service starts through its real entry point, `python -m app.services.main
<name>`, in a process of its own: only there do the log setup, uvicorn's own log
configuration and Python's default level meet. Before, the rows of assist-gate
and assist-api were written at INFO to a logger nobody had configured, and none
of them arrived.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.main import RUNNING

SRC = Path(__file__).resolve().parents[2] / "src"

# The real `main`; only the application (it needs assist-db and the realm) and the
# listening socket are replaced. uvicorn's configuration still sets up its loggers.
DRIVER = """
import logging, sys
import uvicorn
from fastapi import FastAPI
from app.auth.audit import AuditLog
from app.services import main as entry
import app.timer.main as timer

done = []

def rows():
    if done:
        return
    done.append(1)
    AuditLog().person_operation(
        sub="sub-anna", correlation_id="c-1", client="assist-api",
        operation="reminder_release", effect="write", objects=["reminders"], count=1,
    )
    logging.getLogger("assist.tools").warning("tool server flow-use cannot be used now")
    logging.getLogger("assist.turn").info("turn.done {}")
    logging.getLogger("app.db.retention").info("retention.held {}")
    logging.getLogger("papaia.assist.x").info("own line")
    logging.getLogger("httpx").info("HTTP Request: GET https://intern.example/geheim")

async def serve(self, sockets=None):
    self.started = True
    rows()

def due(env, verify=True):
    rows()
    return 0

uvicorn.Server.serve = serve
timer.serve = due
entry.build = lambda service: FastAPI()
sys.argv = ["app.services.main", *sys.argv[1:]]
sys.exit(entry.main())
"""


def _start(
    tmp_path: Path, *args: str, driver_text: str = DRIVER
) -> subprocess.CompletedProcess[str]:
    driver = tmp_path / "driver.py"
    driver.write_text(driver_text, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ASSIST_", "PAPAIA_"))} | {
        "PYTHONPATH": str(SRC),
        "PYTHONUTF8": "1",
    }
    return subprocess.run(  # noqa: S603 - this interpreter and a file of the test
        [sys.executable, str(driver), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
        check=False,
    )


@pytest.mark.req("SE-02", "SE-34")
@pytest.mark.parametrize("service", RUNNING)
def test_an_audit_row_of_every_service_is_one_json_line_on_standard_output(
    tmp_path: Path, service: str
) -> None:
    r = _start(tmp_path, service)
    assert r.returncode == 0, r.stderr
    # Exactly one line, and nothing around the JSON.
    [line] = [x for x in r.stdout.splitlines() if x]
    row = json.loads(line)
    assert row["format"] == "papaia.audit/1" and row["operation"] == "reminder_release"
    assert "papaia.audit/1" not in r.stderr


@pytest.mark.parametrize("service", RUNNING)
def test_the_modules_own_lines_arrive_once_and_no_address_of_a_library(
    tmp_path: Path, service: str
) -> None:
    r = _start(tmp_path, service)
    for text in (
        "WARNING assist.tools: tool server flow-use cannot be used now",
        "INFO assist.turn: turn.done {}",
        "INFO app.db.retention: retention.held {}",
        "INFO papaia.assist.x: own line",
    ):
        assert r.stderr.count(text) == 1, r.stderr
    assert "geheim" not in r.stdout + r.stderr


def test_a_one_shot_step_keeps_its_result_alone_on_standard_output(tmp_path: Path) -> None:
    """The core reads the result of a restore step from standard output."""
    driver = tmp_path / "step.py"
    driver.write_text(
        DRIVER.replace(
            "entry.build = lambda service: FastAPI()",
            "entry.post_restore_from_env = lambda: (rows(), {'done': True})[1]",
        ),
        encoding="utf-8",
    )
    r = subprocess.run(  # noqa: S603 - this interpreter and a file of the test
        [sys.executable, str(driver), "assist-post-restore"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONPATH": str(SRC), "PYTHONUTF8": "1"},
        timeout=120,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"done": True}
    assert r.stderr.count("papaia.audit/1") == 1


# The real serving loop of uvicorn with its signal handling; only its inner loop is
# replaced: it hands over a row and is told to stop at once, as by `docker stop`.
STOPPED = """
import asyncio, os, signal, sys
import uvicorn
from fastapi import FastAPI
from app.auth.audit import AuditLog
from app.db import audit_queue
from app.services import main as entry

class Con:
    def transaction(self):
        return self
    async def __aenter__(self):
        return self
    async def __aexit__(self, *_):
        return False
    async def close(self, timeout=None):
        return None

async def connect():
    await asyncio.sleep(0.5)
    return Con()

async def append(self, con, event):
    print("STORED", event["operation"], flush=True)

async def serve(self, sockets=None):
    self.started = True
    if not store:
        store.append(audit_queue.AuditQueue("", connect=connect))
        AuditLog(store=store[0].put).person_operation(
            sub="sub-anna", correlation_id="c-1", client="assist-api",
            operation="tool_release", effect="write", objects=["tools"], count=1,
        )
        os.kill(os.getpid(), signal.SIGTERM)
    await asyncio.sleep(0.1)

store = []
audit_queue.Outbox.append = append
uvicorn.Server._serve = serve
entry.build = lambda service: FastAPI()
sys.argv = ["app.services.main", *sys.argv[1:]]
sys.exit(entry.main())
"""


@pytest.mark.req("SE-02")
@pytest.mark.parametrize("service", ["assist-api", "assist-core", "assist-gate"])
def test_a_stopped_service_still_writes_the_rows_that_wait(tmp_path: Path, service: str) -> None:
    r = _start(tmp_path, service, driver_text=STOPPED)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("STORED tool_release") == 1
    assert "in this log only" not in r.stderr
