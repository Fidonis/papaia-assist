"""Reminders through backup, delivery and restore (ASS-19-A1, A3; ADR 0048).

The backup is a copy of the stores of the process (memory, reminders with
their jobs and deliveries, the chat window); "removing the stack" drops the
running stores, and the restore takes the copies back, runs `erasure-replay`
over the journal and then `post-restore`, as the platform does before any
service starts. Deliveries go through the signed due event of assist-api.
"""

from __future__ import annotations

import asyncio
import copy
import itertools
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.erasure import ReplayTrigger

from app.api.app import create_app
from app.api.auth import StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core.reminders import Job, MemoryReminders
from app.core.shared import MemoryShared
from app.ops.erasure import (
    Eraser,
    MemorySeq,
    Restored,
    eraser_from_env,
    erasure_replay,
    post_restore,
)

from .asgi import Client
from .test_backup_restore import ANNA, NOW, TOKENS, Clock, _entry, journal_env
from .test_reminders_api import SECRET, _post_due

ZONE = "Europe/Berlin"
CAUGHT_UP = "Nachgeholt nach einer Wiederherstellung"


@dataclass
class Stack:
    c: Client
    s: Installation
    clock: Clock
    rows: list[dict[str, Any]]

    @property
    def store(self) -> MemoryReminders:
        assert isinstance(self.s.reminders, MemoryReminders)
        return self.s.reminders

    @property
    def shared(self) -> MemoryShared:
        assert isinstance(self.s.shared, MemoryShared)
        return self.s.shared

    @property
    def chat(self) -> MemoryWebChat:
        assert isinstance(self.s.chat, MemoryWebChat)
        return self.s.chat

    def lines(self, text: str) -> list[str]:
        """The lines of the chat window that name `text`."""
        return [ln.text for ln in asyncio.run(self.chat.lines("anna")) if text in ln.text]

    def fire(self, at: datetime) -> None:
        """One round of the due service at `at`: every open job reaches assist-api."""
        self.clock.at = at
        found: list[Job] = []

        async def keep(job: Job) -> bool:
            found.append(job)
            return False

        asyncio.run(self.store.fire_due(at, keep))
        for job in found:
            assert _post_due(self.c, job, at=at).status_code == 200


def _stack(
    eraser: Eraser | None,
    *,
    shared: MemoryShared | None = None,
    reminders: MemoryReminders | None = None,
    chat: MemoryWebChat | None = None,
    at: datetime = NOW,
) -> Stack:
    rows: list[dict[str, Any]] = []
    clock = Clock()
    clock.at = at
    s = Installation(
        shared=shared or MemoryShared(),
        chat=chat or MemoryWebChat(),
        reminders=reminders or MemoryReminders(),
        due_secret=SECRET,
        clock=clock,
        audit=AuditLog(emit=rows.append),
        erasure=eraser,
    )
    return Stack(Client(create_app(s, StaticVerifier(TOKENS))), s, clock, rows)


@dataclass(frozen=True)
class Backup:
    shared: MemoryShared
    reminders: MemoryReminders
    chat: MemoryWebChat


def _backup(st: Stack) -> Backup:
    held = copy.deepcopy(st.shared._memory)  # noqa: SLF001 - the rows of the backup
    shared = MemoryShared(_memory=held, _ids=itertools.count(max(held, default=0) + 1))
    return Backup(shared, copy.deepcopy(st.store), copy.deepcopy(st.chat))


def _restore(backup: Backup, eraser: Eraser, at: datetime) -> tuple[Stack, dict[str, int]]:
    """The platform's restore: copies back, `erasure-replay`, `post-restore`, then start."""
    restored = Restored.of_process(backup.shared, backup.reminders, MemorySeq())
    asyncio.run(erasure_replay(eraser, restored, trigger=ReplayTrigger.RESTORE, now=at))
    counts = asyncio.run(post_restore(backup.reminders, now=at))
    return _stack(
        eraser, shared=backup.shared, reminders=backup.reminders, chat=backup.chat, at=at
    ), counts


def _item(st: Stack, rid: str) -> dict[str, Any]:
    r = st.c.get("/api/v2/me/reminders/items", headers=ANNA)
    assert r.status_code == 200, r.text
    found: dict[str, Any] = next(i for i in r.json()["items"] if i["id"] == rid)
    return found


@pytest.mark.req("OP-05", "FA-52")
def test_memory_and_reminders_come_back_and_r1_is_delivered_once_at_its_time(
    tmp_path: Path,
) -> None:
    # ASS-19-A1: E1, E2, R1 (due in 1 h), R2; backup; stack and volumes gone; restore.
    eraser = eraser_from_env(journal_env(tmp_path), audit=AuditLog(emit=lambda _row: None))
    assert eraser is not None
    st = _stack(eraser)
    e1 = asyncio.run(st.shared.remember(_entry("E1 Lieblingsfarbe blau")))
    e2 = asyncio.run(st.shared.remember(_entry("E2 Kaffee schwarz")))
    r1 = asyncio.run(st.store.create("anna", "R1", NOW + timedelta(hours=1), ZONE, max_active=9))
    r2 = asyncio.run(st.store.create("anna", "R2", NOW + timedelta(days=2), ZONE, max_active=9))
    backup = _backup(st)
    del st  # the stack with its volumes is gone

    back, counts = _restore(backup, eraser, NOW + timedelta(minutes=10))
    assert counts == {"reminders_held": 0, "reminders_caught_up": 0}
    assert set(dict(asyncio.run(back.shared.memory("anna")))) == {e1, e2}
    assert {r.id for r in asyncio.run(back.store.listing("anna"))} == {r1.id, r2.id}

    back.fire(NOW + timedelta(minutes=59))
    assert back.lines("R1") == []
    back.fire(NOW + timedelta(hours=1))
    back.fire(NOW + timedelta(hours=1, minutes=5))
    back.fire(NOW + timedelta(hours=3))
    # Exactly once, at its time: neither late nor marked as caught up.
    assert back.lines("R1") == ["Erinnerung: R1"]
    assert _item(back, r1.id)["fields"]["caught_up"] is False
    assert asyncio.run(back.store.get("anna", r2.id)).state == "geplant"  # type: ignore[union-attr]


@pytest.mark.req("OP-05")
def test_r2_delivered_after_the_backup_is_not_delivered_again_with_its_journal(
    tmp_path: Path,
) -> None:
    # ASS-19-A3 with the journal kept: zero further deliveries.
    eraser = eraser_from_env(journal_env(tmp_path), audit=AuditLog(emit=lambda _row: None))
    assert eraser is not None
    st = _stack(eraser)
    r2 = asyncio.run(st.store.create("anna", "R2", NOW + timedelta(minutes=5), ZONE, max_active=9))
    backup = _backup(st)
    st.fire(NOW + timedelta(minutes=5))
    assert st.lines("R2") == ["Erinnerung: R2"]

    back, counts = _restore(backup, eraser, NOW + timedelta(minutes=30))
    assert counts["reminders_caught_up"] == 0
    back.fire(NOW + timedelta(minutes=30))
    back.fire(NOW + timedelta(hours=2))
    assert back.lines("R2") == []
    assert asyncio.run(back.store.get("anna", r2.id)).state == "zugestellt"  # type: ignore[union-attr]


@pytest.mark.req("OP-05")
def test_without_its_journal_line_r2_is_delivered_once_more_marked_as_caught_up(
    tmp_path: Path,
) -> None:
    # ASS-19-A3 with the line lost: at most once more, marked "nachgeholt".
    eraser = eraser_from_env(journal_env(tmp_path), audit=AuditLog(emit=lambda _row: None))
    assert eraser is not None
    st = _stack(eraser)
    r2 = asyncio.run(st.store.create("anna", "R2", NOW + timedelta(minutes=5), ZONE, max_active=9))
    backup = _backup(st)
    st.fire(NOW + timedelta(minutes=5))

    lost = tmp_path / "lost"
    lost.mkdir()
    empty = eraser_from_env(journal_env(lost), audit=AuditLog(emit=lambda _row: None))
    assert empty is not None
    back, counts = _restore(backup, empty, NOW + timedelta(minutes=30))
    assert counts == {"reminders_held": 0, "reminders_caught_up": 1}
    back.fire(NOW + timedelta(minutes=30))
    back.fire(NOW + timedelta(minutes=45))
    back.fire(NOW + timedelta(hours=5))
    (line,) = back.lines("R2")
    assert line.startswith("Erinnerung: R2\n")
    assert CAUGHT_UP in line
    assert "20.11.2026, 15:05 Uhr" in line
    # Not also the late sentence: one mark is enough.
    assert "Verspätet" not in line
    item = _item(back, r2.id)
    assert item["fields"]["caught_up"] is True
    assert item["fields"]["status"] == "zugestellt"
    delivered = [r for r in back.rows if r.get("operation") == "reminder_deliver"]
    assert len(delivered) == 1


@pytest.mark.req("OP-05")
def test_a_reminder_due_after_the_restore_is_not_marked_as_caught_up(tmp_path: Path) -> None:
    eraser = eraser_from_env(journal_env(tmp_path), audit=AuditLog(emit=lambda _row: None))
    assert eraser is not None
    st = _stack(eraser)
    asyncio.run(st.store.create("anna", "R3", NOW + timedelta(hours=2), ZONE, max_active=9))
    backup = _backup(st)
    back, counts = _restore(backup, eraser, NOW + timedelta(hours=1))
    assert counts["reminders_caught_up"] == 0
    back.fire(NOW + timedelta(hours=2))
    assert back.lines("R3") == ["Erinnerung: R3"]
