"""The platform halt as every service of the assistant reads it (PLT-61, OPS-20, KE-15).

The core writes `state/halt.json` by renaming a complete file into place; the
reader asks one `stat` before each effect and fails closed. The timing test
follows the measuring point of the security spec §4.11: from the moment the
file is in place to the last start of an effect.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path

import pytest
import yaml
from papaia_kit.halt import HaltGuard, parse

from app.core.halt import watch_from_env
from app.core.stops import StopTarget, stop_check, wanted

SINCE = 1_790_000_000


def doc(**over: object) -> bytes:
    base: dict[str, object] = {"active": True, "since": SINCE, "reason": "drill", "by": "host:root"}
    return json.dumps({**base, **over}).encode()


def put(folder: Path, data: bytes) -> None:
    tmp = folder / ".halt.json.tmp"
    tmp.write_bytes(data)
    tmp.replace(folder / "halt.json")


@pytest.mark.req("FA-73", "NF-06")
def test_a_valid_file_says_whether_the_platform_is_halted() -> None:
    assert parse(doc()).active is True
    assert parse(doc(active=False)).active is False


@pytest.mark.req("FA-73", "NF-06")
@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not json",
        b"[]",
        b"\xff\xfe",
        json.dumps({"active": False}).encode(),
        doc(active="no"),
        doc(active=0),
        doc(since=True),
        doc(since=-1),
        doc(since="2026-11-23"),
        doc(reason=None),
        doc(reason="x" * 501),
        doc(by=""),
        doc(by="x" * 256),
        json.dumps({"active": False, "since": 1, "reason": "", "by": "a", "more": 1}).encode(),
        b" " * 4097,
    ],
)
def test_an_unusable_file_counts_as_a_halt(data: bytes) -> None:
    assert parse(data).active is True


@pytest.mark.req("FA-73", "NF-06")
def test_no_file_is_no_halt_but_a_missing_folder_is_one(tmp_path: Path) -> None:
    assert HaltGuard(tmp_path).halted() is False
    assert HaltGuard(tmp_path / "absent").halted() is True


@pytest.mark.req("FA-73", "NF-06")
def test_a_symlink_or_a_folder_in_place_of_the_file_counts_as_a_halt(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.json"
    target.write_bytes(doc(active=False))
    (tmp_path / "halt.json").symlink_to(target)
    assert HaltGuard(tmp_path).halted() is True
    other = tmp_path / "b"
    (other / "halt.json").mkdir(parents=True)
    assert HaltGuard(other).halted() is True


@pytest.mark.req("FA-73", "NF-06")
def test_an_unreadable_file_counts_as_a_halt(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    put(tmp_path, doc(active=False))
    (tmp_path / "halt.json").chmod(0)
    try:
        assert HaltGuard(tmp_path).halted() is True
    finally:
        (tmp_path / "halt.json").chmod(0o644)


@pytest.mark.req("FA-73", "NF-06")
def test_a_renamed_file_is_seen_at_the_next_question(tmp_path: Path) -> None:
    watch = HaltGuard(tmp_path)
    assert watch.halted() is False
    put(tmp_path, doc())
    assert watch.halted() is True
    put(tmp_path, doc(active=False))
    assert watch.halted() is False


@pytest.mark.req("FA-73", "NF-06")
def test_the_file_is_read_again_after_the_poll_interval_even_when_stat_looks_the_same(
    tmp_path: Path,
) -> None:
    now = [0.0]
    watch = HaltGuard(tmp_path, clock=lambda: now[0])
    put(tmp_path, doc(active=False))
    assert watch.halted() is False
    path = tmp_path / "halt.json"
    st = path.stat()
    # Same size and times: only the poll finds it.
    path.write_bytes(doc(active=True, reason="dril1"))
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    now[0] = 5.0
    assert watch.halted() is True


@pytest.mark.req("FA-73", "NF-06")
def test_a_new_reader_after_a_restart_sees_the_halt(tmp_path: Path) -> None:
    put(tmp_path, doc())
    assert HaltGuard(tmp_path).halted() is True


@pytest.mark.req("FA-73", "NF-06")
def test_the_folder_comes_from_the_environment(tmp_path: Path) -> None:
    assert watch_from_env({}) is None
    watch = watch_from_env({"PAPAIA_HALT_DIR": str(tmp_path)})
    assert watch is not None and watch.enabled


class Rows:
    def __init__(self, rows: set[tuple[str, str]] | None = None, *, broken: bool = False) -> None:
        self.rows = rows or set()
        self.broken = broken
        self.asked: list[StopTarget] = []

    async def __call__(self, t: StopTarget) -> frozenset[str]:
        self.asked.append(t)
        if self.broken:
            raise ConnectionError("assist-db is away")
        return frozenset(s for s, v in self.rows if (s, v) in wanted(t))


def ask(check: object, action: str = "mail.draft") -> frozenset[str]:
    return asyncio.run(check(action))  # type: ignore[operator]


@pytest.mark.req("FA-73", "NF-06")
def test_the_stop_check_of_core_and_gate_adds_the_platform_halt(tmp_path: Path) -> None:
    rows = Rows()
    check = stop_check(rows, HaltGuard(tmp_path), channel="web", assistant="fido", person="anna")
    assert ask(check) == frozenset()
    put(tmp_path, doc())
    assert ask(check) == {"platform"}


@pytest.mark.req("FA-73", "NF-06")
def test_the_stop_check_asks_for_the_person_of_the_assistant() -> None:
    # ASS-34-A4: the core of anna's assistant is held by her stop, ben's is not.
    rows = Rows({("person", "anna")})
    anna = stop_check(rows, None, channel="web", assistant="fido", person="anna")
    ben = stop_check(rows, None, channel="web", assistant="fido", person="ben")
    assert ask(anna) == {"person"} and ask(ben) == frozenset()
    assert rows.asked[0] == StopTarget("web", "fido", "mail.draft", person="anna")


@pytest.mark.req("FA-73", "NF-06")
def test_stops_that_cannot_be_read_hold_everything() -> None:
    check = stop_check(Rows(broken=True), None, channel="web", assistant="fido")
    assert ask(check) == {"installation"}


@pytest.mark.req("FA-73", "NF-06")
def test_no_effect_starts_after_the_halt_file_is_in_place(tmp_path: Path) -> None:
    """A stand-in module acts every 20 ms, each effect guarded by the stop check.

    Measured from the rename of the file to the last start of an effect: OPS-20-A3
    allows 10 s; the reader asks before every effect, so none may start after it.
    """
    check = stop_check(Rows(), HaltGuard(tmp_path), channel="web", assistant="fido")
    starts: list[float] = []
    done = threading.Event()

    def module() -> None:
        while not done.is_set():
            started = time.monotonic()
            if not ask(check, "mail.send"):
                starts.append(started)
            time.sleep(0.02)

    worker = threading.Thread(target=module)
    worker.start()
    time.sleep(0.3)
    put(tmp_path, doc())
    placed = time.monotonic()
    time.sleep(0.5)
    done.set()
    worker.join()
    assert starts and starts[0] < placed
    assert max(starts) <= placed + 10  # OPS-20-A3
    assert all(t <= placed for t in starts)


@pytest.mark.req("FA-73", "NF-06")
def test_the_services_that_act_get_the_state_folder_read_only() -> None:
    """The folder, never the file (a renamed file stays invisible); never created here."""
    compose = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "deploy/papaia-addon/docker-compose.yml").read_text()
    )
    for name in ("assist-api", "assist-core", "assist-gate"):
        service = compose["services"][name]
        target = service["environment"]["PAPAIA_HALT_DIR"]
        [mount] = [m for m in service["volumes"] if isinstance(m, dict) and m["target"] == target]
        assert mount["source"].endswith("/state") and mount["read_only"] is True
        assert mount["bind"]["create_host_path"] is False
    # The due service carries no state of its own: assist-api holds its deliveries.
    assert "PAPAIA_HALT_DIR" not in compose["services"]["assist-timer"]["environment"]
