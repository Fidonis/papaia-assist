"""Memory and reminders through backup and restore (ASS-19, RE-06, RE-47; ADR 0048).

The backup is a copy of the stores of the process; the restore takes that copy
back and runs the module action `erasure-replay` over the journal the API wrote
meanwhile. The database side of the same action is checked live in
`tests/live/test_erasure_replay_live.py`.
"""

from __future__ import annotations

import asyncio
import copy
import itertools
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from papaia_kit.erasure import Kind, ReplayTrigger, read_journal

from app.api.app import create_app
from app.api.auth import Caller
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core.memory import PERSONAL, MemoryEntry
from app.core.reminders import Job, MemoryReminders
from app.core.shared import MemoryShared
from app.ops.erasure import MODULE, Eraser, MemorySeq, Restored, eraser_from_env, erasure_replay

from .asgi import Client
from .signed_in import Aged, AgedVerifier
from .test_reminders_api import SECRET, _post_due

NOW = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)
# A recent sign-in: deleting a whole category asks for one (contract 2).
TOKENS: dict[str, Caller | Aged] = {
    "t-anna": Aged(Caller("anna", frozenset({"assist-member"}), azp="papaia-me"))
}
ANNA = {"Authorization": "Bearer t-anna"}
ITEMS = "/api/v2/me/memory_entries/items"


class Clock:
    def __init__(self) -> None:
        self.at = NOW

    def __call__(self) -> datetime:
        return self.at


def journal_env(tmp: Path) -> dict[str, str]:
    key = tmp / "erasure-hmac"
    key.write_text("5a" * 32 + "\n", encoding="ascii")
    target = tmp / "backup" / "erasure-journal"
    target.mkdir(parents=True)
    # The core creates the module's journal file and binds it; the kit never makes it.
    (target / f"{MODULE}.jsonl").touch(mode=0o600)
    local = tmp / "papaia-erasure"
    local.mkdir()
    return {
        "ASSIST_ERASURE_TARGET_DIR": str(target),
        "ASSIST_ERASURE_LOCAL_DIR": str(local),
        "ASSIST_ERASURE_KEY_FILE": str(key),
    }


def _setup(tmp: Path) -> tuple[Client, Installation, Clock, list[dict[str, Any]], Eraser]:
    rows: list[dict[str, Any]] = []
    audit = AuditLog(emit=rows.append)
    eraser = eraser_from_env(journal_env(tmp), audit=audit)
    assert eraser is not None
    clock = Clock()
    s = Installation(
        shared=MemoryShared(),
        chat=MemoryWebChat(),
        reminders=MemoryReminders(),
        due_secret=SECRET,
        clock=clock,
        audit=audit,
        erasure=eraser,
    )
    return Client(create_app(s, AgedVerifier(TOKENS))), s, clock, rows, eraser


def _entry(content: str) -> MemoryEntry:
    at = int(NOW.timestamp())
    return MemoryEntry(
        owner="anna",
        content=content,
        kind="fact",
        origin_room="dm",
        origin_message="m",
        origin_at=at,
        label=PERSONAL,
        confirmed=True,
        derived=False,
        created_at=at,
        expires_at=at + 86400 * 365,
    )


def _due_jobs(store: MemoryReminders, at: datetime) -> list[Job]:
    found: list[Job] = []

    async def keep(job: Job) -> bool:
        found.append(job)
        return False

    asyncio.run(store.fire_due(at, keep))
    return found


def _etag(c: Client, group: str, item: object) -> str:
    r = c.get(f"/api/v2/me/{group}/items", headers=ANNA)
    assert r.status_code == 200, r.text
    tag: str = next(i["etag"] for i in r.json()["items"] if i["id"] == str(item))
    return tag


def _backup(s: Installation) -> tuple[MemoryShared, MemoryReminders, MemorySeq]:
    """The stores as a backup holds them: entries, reminders, jobs, deliveries, position."""
    shared, reminders = s.shared, s.reminders
    assert isinstance(shared, MemoryShared)
    assert isinstance(reminders, MemoryReminders)
    held = copy.deepcopy(shared._memory)  # noqa: SLF001 - the rows of the backup
    copied = MemoryShared(_memory=held, _ids=itertools.count(max(held, default=0) + 1))
    return copied, copy.deepcopy(reminders), MemorySeq()


def _restore(backup: tuple[MemoryShared, MemoryReminders, MemorySeq]) -> Restored:
    shared, reminders, seq = backup
    return Restored.of_process(shared, reminders, seq)


@pytest.mark.req("FA-52")
def test_restore_reapplies_a_deleted_entry(tmp_path: Path) -> None:
    c, s, clock, rows, eraser = _setup(tmp_path)
    assert isinstance(s.shared, MemoryShared)
    e1 = asyncio.run(s.shared.remember(_entry("E1 Lieblingsfarbe blau")))
    e2 = asyncio.run(s.shared.remember(_entry("E2 Kaffee schwarz")))
    backup = _backup(s)

    etag = _etag(c, "memory_entries", e1)
    r = c.post(
        f"{ITEMS}/{e1}/delete",
        headers={**ANNA, "If-Match": etag, "Idempotency-Key": "k1"},
        json={},
    )
    assert r.status_code == 200, r.text

    restored = _restore(backup)
    assert e1 in dict(asyncio.run(restored.memory.memory("anna")))
    result = asyncio.run(
        erasure_replay(eraser, restored, trigger=ReplayTrigger.RESTORE, now=clock.at)
    )
    kept = dict(asyncio.run(restored.memory.memory("anna")))
    assert e1 not in kept
    assert e2 in kept
    assert result.applied == 1
    assert result.by_kind == {"erase": 1}
    # The applied position stays with the restored state: a second run applies nothing.
    again = asyncio.run(
        erasure_replay(eraser, restored, trigger=ReplayTrigger.RESTORE, now=clock.at)
    )
    assert again.applied == 0
    assert asyncio.run(restored.seq.get()) == result.last_seq
    replayed = [row for row in rows if row.get("event") == "erasure_replayed"]
    assert len(replayed) == 2
    assert replayed[0]["result"] == "allowed"
    assert replayed[0]["detail"]["trigger"] == "restore"


def test_the_journal_holds_references_only(tmp_path: Path) -> None:
    c, s, _clock, rows, _eraser = _setup(tmp_path)
    assert isinstance(s.shared, MemoryShared)
    e1 = asyncio.run(s.shared.remember(_entry("E1 geheim")))
    etag = _etag(c, "memory_entries", e1)
    c.post(
        f"{ITEMS}/{e1}/delete",
        headers={**ANNA, "If-Match": etag, "Idempotency-Key": "k1"},
        json={},
    )
    raw = (tmp_path / "backup" / "erasure-journal" / f"{MODULE}.jsonl").read_text()
    assert "geheim" not in raw
    assert "anna" not in raw
    (line,) = read_journal(MODULE, [tmp_path / "backup" / "erasure-journal"])
    assert line.kind is Kind.ERASE
    assert line.object_ref == f"memory:{e1}"
    journaled = [row for row in rows if row.get("event") == "erasure_journaled"]
    assert len(journaled) == 1
    assert "anna" not in json.dumps(journaled)


def test_a_reminder_delivered_after_the_backup_is_not_delivered_again(tmp_path: Path) -> None:
    c, s, clock, _rows, eraser = _setup(tmp_path)
    store = s.reminders
    assert isinstance(store, MemoryReminders)
    r1 = asyncio.run(
        store.create("anna", "R1", NOW + timedelta(hours=1), "Europe/Berlin", max_active=50)
    )
    r2 = asyncio.run(
        store.create("anna", "R2", NOW + timedelta(minutes=5), "Europe/Berlin", max_active=50)
    )
    assert isinstance(s.shared, MemoryShared)
    backup = _backup(s)

    # R2 becomes due and is delivered after the backup.
    clock.at = NOW + timedelta(minutes=5)
    (job,) = _due_jobs(store, clock.at)
    assert _post_due(c, job, at=clock.at).status_code == 200
    assert asyncio.run(store.get("anna", r2.id)).state == "zugestellt"  # type: ignore[union-attr]

    restored = _restore(backup)
    result = asyncio.run(
        erasure_replay(eraser, restored, trigger=ReplayTrigger.RESTORE, now=clock.at)
    )
    assert result.by_kind == {"delivery": 1}
    back = restored.reminders
    assert isinstance(back, MemoryReminders)
    assert asyncio.run(back.get("anna", r2.id)).state == "zugestellt"  # type: ignore[union-attr]
    # The restored job of R2 settles without a second line; R1 is still planned.
    (old_job,) = _due_jobs(back, clock.at)
    assert asyncio.run(back.due(old_job.job_id, clock.at)) == "settled"
    assert asyncio.run(back.get("anna", r1.id)).state == "geplant"  # type: ignore[union-attr]
    later = NOW + timedelta(hours=1)
    (r1_job,) = [j for j in _due_jobs(back, later) if j.due_at == later]
    assert asyncio.run(back.due(r1_job.job_id, NOW + timedelta(hours=1))) != "settled"


def test_a_deleted_reminder_stays_deleted_after_restore(tmp_path: Path) -> None:
    c, s, clock, _rows, eraser = _setup(tmp_path)
    store = s.reminders
    assert isinstance(store, MemoryReminders)
    r1 = asyncio.run(
        store.create("anna", "R1", NOW + timedelta(hours=1), "Europe/Berlin", max_active=50)
    )
    assert isinstance(s.shared, MemoryShared)
    backup = _backup(s)
    path = f"/api/v2/me/reminders/items/{r1.id}"
    etag = _etag(c, "reminders", r1.id)
    r = c.post(
        f"{path}/delete", headers={**ANNA, "If-Match": etag, "Idempotency-Key": "k"}, json={}
    )
    assert r.status_code == 200, r.text
    restored = _restore(backup)
    asyncio.run(erasure_replay(eraser, restored, trigger=ReplayTrigger.RESTORE, now=clock.at))
    assert asyncio.run(restored.reminders.get("anna", r1.id)) is None


def test_erasing_a_category_is_one_subject_entry(tmp_path: Path) -> None:
    c, s, clock, _rows, eraser = _setup(tmp_path)
    assert isinstance(s.shared, MemoryShared)
    asyncio.run(s.shared.remember(_entry("E1")))
    asyncio.run(s.shared.remember(_entry("E2")))
    backup = _backup(s)
    r = c.post(
        "/api/v2/me/data/memory/erase",
        headers={**ANNA, "Idempotency-Key": "k"},
        json={},
    )
    assert r.status_code == 200, r.text
    restored = _restore(backup)
    result = asyncio.run(
        erasure_replay(eraser, restored, trigger=ReplayTrigger.RESTORE, now=clock.at)
    )
    assert result.by_kind == {"erase_subject": 1}
    assert asyncio.run(restored.memory.memory("anna")) == []


def test_no_deletion_without_a_journal_line(tmp_path: Path) -> None:
    c, s, _clock, _rows, _eraser = _setup(tmp_path)
    assert isinstance(s.shared, MemoryShared)
    e1 = asyncio.run(s.shared.remember(_entry("E1")))
    local = tmp_path / "papaia-erasure"
    local.chmod(0o500)
    try:
        etag = _etag(c, "memory_entries", e1)
        r = c.post(
            f"{ITEMS}/{e1}/delete",
            headers={**ANNA, "If-Match": etag, "Idempotency-Key": "k1"},
            json={},
        )
    finally:
        local.chmod(0o700)
    assert r.status_code == 503
    assert r.json()["code"] == "maintenance"
    # The entry stays: a deletion the journal cannot hold would come back after a restore.
    assert e1 in dict(asyncio.run(s.shared.memory("anna")))


@pytest.mark.parametrize(
    "missing",
    ["ASSIST_ERASURE_TARGET_DIR", "ASSIST_ERASURE_LOCAL_DIR", "ASSIST_ERASURE_KEY_FILE"],
)
def test_a_partial_journal_setting_is_refused(tmp_path: Path, missing: str) -> None:
    env = journal_env(tmp_path)
    env[missing] = ""
    with pytest.raises(SystemExit, match=missing):
        eraser_from_env(env, audit=AuditLog(emit=lambda _row: None))


def test_without_settings_there_is_no_journal() -> None:
    assert eraser_from_env({}, audit=AuditLog(emit=lambda _row: None)) is None


@pytest.mark.req("FA-52")
@pytest.mark.parametrize("state", ["missing", "link", "read-only", "folder"])
def test_a_writer_starts_only_with_the_journal_file_the_core_hands_over(
    tmp_path: Path, state: str
) -> None:
    # The core creates `<module>.jsonl` and binds it into the writer services; with the
    # folder there but no such file a line would land in that folder and never reach the
    # backup target, so the service does not start.
    env = journal_env(tmp_path)
    journal = Path(env["ASSIST_ERASURE_TARGET_DIR"]) / f"{MODULE}.jsonl"
    journal.unlink()
    if state == "link":
        (tmp_path / "elsewhere.jsonl").touch()
        journal.symlink_to(tmp_path / "elsewhere.jsonl")
    elif state == "read-only":
        if os.geteuid() == 0:
            pytest.skip("root writes a file of mode 0400")
        journal.touch(mode=0o400)
    elif state == "folder":
        journal.mkdir()
    with pytest.raises(SystemExit, match=f"{MODULE}.jsonl"):
        eraser_from_env(env, audit=AuditLog(emit=lambda _row: None))


@pytest.mark.req("FA-52")
def test_without_the_lifecycle_profile_the_lines_wait_in_the_local_copy(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Without the core's lifecycle profile the core binds no journal file (Assist #1):
    # the writer starts, keeps every line in the local copy and hands them over once
    # the core binds the file, as the core's contract describes.
    env = journal_env(tmp_path)
    target = Path(env["ASSIST_ERASURE_TARGET_DIR"])
    (target / f"{MODULE}.jsonl").unlink()
    target.rmdir()
    with caplog.at_level("WARNING", logger="assist.erasure"):
        eraser = eraser_from_env(env, audit=AuditLog(emit=lambda _row: None))
    assert eraser is not None
    assert "lifecycle profile" in caplog.text
    eraser.memory("anna", 7, reason="person_request")
    assert eraser.journal.status().target_pending == 1
    target.mkdir(exist_ok=True)
    (target / f"{MODULE}.jsonl").touch(mode=0o600)
    eraser.journal.flush()
    assert eraser.journal.status().target_pending == 0
    assert len((target / f"{MODULE}.jsonl").read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.req("FA-52")
def test_the_journal_is_named_after_the_addon_as_the_core_names_it() -> None:
    manifest = yaml.safe_load(
        (
            Path(__file__).resolve().parents[2] / "deploy" / "papaia-addon" / "papaia-app.yaml"
        ).read_text(encoding="utf-8")
    )
    assert MODULE == manifest["name"] == "papaia-assist"
