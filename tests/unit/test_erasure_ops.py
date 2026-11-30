"""Module actions after a restore and the Matrix switch (ASS-19, ASS-43; ADR 0048)."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.erasure import ErasureKey, JournalEntry, Kind, ReplayError, ReplayTrigger

from app.auth.audit import AuditLog
from app.core.reminders import MemoryReminders
from app.core.shared import MemoryShared
from app.ops.erasure import (
    MODULE,
    MemorySeq,
    Restored,
    UnknownEntryError,
    apply_entry,
    eraser_from_env,
    erasure_replay,
    post_restore,
)
from app.services import matrix_bridge

NOW = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)
KEY = ErasureKey(b"k" * 32)


def _env(tmp: Path) -> dict[str, str]:
    key = tmp / "erasure-hmac"
    key.write_text("6b" * 32, encoding="ascii")
    target = tmp / "target"
    target.mkdir()
    # The core creates the module's journal file; the kit only appends to it.
    (target / f"{MODULE}.jsonl").touch(mode=0o600)
    local = tmp / "local"
    local.mkdir()
    return {
        "ASSIST_ERASURE_TARGET_DIR": str(target),
        "ASSIST_ERASURE_LOCAL_DIR": str(local),
        "ASSIST_ERASURE_KEY_FILE": str(key),
    }


def _entry(kind: Kind, ref: str, sub: str = "anna", seq: int = 1) -> JournalEntry:
    return JournalEntry(
        id=str(uuid.uuid4()),
        module=MODULE,
        seq=seq,
        kind=kind,
        object_ref=ref,
        subject_ref=KEY.subject_ref(sub),
        at="2026-11-20T14:00:00.000Z",
        reason="user_request",
    )


def _restored() -> Restored:
    return Restored.of_process(MemoryShared(), MemoryReminders(), MemorySeq())


def test_an_entry_of_a_person_not_in_the_restored_state_changes_nothing() -> None:
    target = _restored()
    asyncio.run(apply_entry(_entry(Kind.ERASE, "memory:7", sub="nobody"), target, KEY, NOW))


@pytest.mark.parametrize(
    ("kind", "ref"),
    [
        (Kind.ERASE, "memory:0"),
        (Kind.ERASE, "case:4"),
        (Kind.ERASE_SUBJECT, "chat"),
        (Kind.DELIVERY, "reminder:zz"),
        (Kind.REVOKE, "grant:1"),
    ],
)
def test_an_entry_the_module_does_not_write_stops_the_replay(kind: Kind, ref: str) -> None:
    target = _restored()
    shared = target.memory
    assert isinstance(shared, MemoryShared)
    asyncio.run(shared.remember(_memory("x")))
    with pytest.raises(UnknownEntryError):
        asyncio.run(apply_entry(_entry(kind, ref), target, KEY, NOW))


def _memory(content: str) -> Any:
    from app.core.memory import PERSONAL, MemoryEntry  # noqa: PLC0415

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
        expires_at=at + 86400,
    )


def test_a_failing_entry_keeps_the_position_before_it(tmp_path: Path) -> None:
    rows: list[dict[str, Any]] = []
    eraser = eraser_from_env(_env(tmp_path), audit=AuditLog(emit=rows.append))
    assert eraser is not None
    eraser.memory("anna", 1, reason="user_request")
    eraser.journal.record(Kind.REVOKE, object_ref="grant:1", sub="anna", reason="user_request")
    target = _restored()
    shared = target.memory
    assert isinstance(shared, MemoryShared)
    asyncio.run(shared.remember(_memory("E1")))
    with pytest.raises(ReplayError):
        asyncio.run(erasure_replay(eraser, target, trigger=ReplayTrigger.RESTORE, now=NOW))
    assert asyncio.run(target.seq.get()) == 1
    assert asyncio.run(shared.memory("anna")) == []
    (failed,) = [r for r in rows if r.get("event") == "erasure_replayed"]
    assert failed["result"] == "error"


def test_post_restore_holds_reminders_by_occasion() -> None:
    store = MemoryReminders()
    by_time = asyncio.run(
        store.create("anna", "Zeit", NOW + timedelta(hours=1), "UTC", max_active=9)
    )
    occasion = asyncio.run(
        store.create("anna", "Anlass", NOW + timedelta(days=1), "UTC", max_active=9)
    )
    store._reminders[occasion.id] = replace(occasion, trigger="anlass")  # noqa: SLF001 - no form yet
    rows: list[dict[str, Any]] = []
    counts = asyncio.run(post_restore(store, now=NOW, audit=AuditLog(emit=rows.append)))
    assert counts == {"reminders_held": 1, "reminders_caught_up": 0}
    (row,) = rows
    assert row["event"] == "post_restore_applied"
    assert row["detail"] == {"count": 1}
    assert asyncio.run(store.get("anna", occasion.id)).state == "angehalten"  # type: ignore[union-attr]
    assert asyncio.run(store.get("anna", by_time.id)).state == "geplant"  # type: ignore[union-attr]
    assert asyncio.run(post_restore(store, now=NOW)) == {
        "reminders_held": 0,
        "reminders_caught_up": 0,
    }


def test_the_matrix_channel_is_off_unless_switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASSIST_MATRIX_URL", "https://matrix.example.test")
    monkeypatch.setenv("ASSIST_MATRIX_TOKEN", "x")
    monkeypatch.delenv("ASSIST_MATRIX_ENABLED", raising=False)
    with pytest.raises(SystemExit, match="ASSIST_MATRIX_ENABLED"):
        matrix_bridge.main()
    monkeypatch.setenv("ASSIST_MATRIX_ENABLED", "yes")
    with pytest.raises(SystemExit, match="ASSIST_MATRIX_ENABLED"):
        matrix_bridge.main()
