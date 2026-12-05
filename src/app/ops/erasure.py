"""Erasure journal of Assistant and the module actions after a restore (ASS-19; ADR 0048).

Every deletion of a memory entry or a reminder and every delivery of a reminder
writes one line to the module's journal through the kit writer
(`papaia_kit.erasure`, RE-06, RE-47) before the change commits; the line holds
references only (`memory:<id>`, `reminder:<id>`, the delivery key), never
content, and the person only as `HMAC(erasure-hmac, sub)`. The journal lies in
the backup target, not in the backup, so it outlives a restore.

The core (from 1.10.0) creates the module's journal `<module>.jsonl` at the
target, named after the add-on (`papaia-assist`), and binds that one file into
the writer services alone: assist-api, the service behind the personal-area
entry, and assist-migrate, the service of the action `erasure-replay`. A writer
checks at its start that the file is there and writable; the kit's writer never
creates it. Without the core's lifecycle profile the core binds nothing: the
lines stay in the local copy and the writer hands them over at the first write
after the core binds the journal, as the core's contract describes. assist-core
writes no line itself: it asks assist-api for each one (`app.ops.erasure_link`)
and deletes only after the line is written.

`erasure_replay` is the module action `erasure-replay`: `papaia-ctl restore`,
`rollback` and `recover-snapshot` call it once, after the database is back and
before the services start. It applies every line after the position the
restored database holds, in order, and stores the position after each line;
the module never replays on its own. `post_restore` is the module action
`post-restore`: reminders by occasion wait as `angehalten` until the person
renews the delegation (ASS-19-A4), and every open delivery job for a due
time before the restore is marked as caught up: delivered at most once more,
marked "nachgeholt", without a fallback (ASS-19-A3). Deletions by the
retention run are not journalled: a restored entry past its expiry is due
again at the next run.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import stat
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

from papaia_kit.correlation import accept_correlation_id
from papaia_kit.erasure import (
    AuditSink,
    ErasureJournal,
    ErasureKey,
    JournalConflictError,
    JournalCorruptError,
    JournalEntry,
    JournalGapError,
    JournalUnavailableError,
    Kind,
    ReplayError,
    ReplayResult,
    ReplayTrigger,
    erasure_replayed_event,
    replay,
)

from app.core.memory import MemoryEntry
from app.core.reminders import DELIVERABLE, Due, ReminderStore, next_due, stamp

# The journal's name: the add-on's name, which the core gives the journal file
# `<module>.jsonl` at the backup target and which every line carries.
MODULE = "papaia-assist"
# The row of the applied position in `assist.erasure_state` (migration 0025).
STATE_KEY = "assist"
API_WRITER = "papaia-assist/assist-api"
CALLER = "papaia-ctl"

# Object references: one entry, one reminder, or all of one kind of a person.
MEMORY = "memory"
REMINDERS = "reminders"
_MEMORY_ENTRY = re.compile(r"memory:([1-9][0-9]{0,18})")
_REMINDER = re.compile(r"reminder:([0-9a-f]{32})")
# The delivery key of `app.core.reminders.Due.key`: reminder, due time, attempt.
_DELIVERY = re.compile(
    r"reminder:([0-9a-f]{32}):(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z):([1-9]\d{0,2})"
)

# Reasons are short codes (kit), never free text.
PERSON_REQUEST = "user_request"
LEAVER = "leaver"


class UnknownEntryError(ValueError):
    """A journal line this module does not write; the replay stops before it."""


@dataclass(frozen=True)
class Eraser:
    """The module's writer: one line per deletion or delivery, before it commits.

    A write that fails raises (`JournalUnavailableError` when the local copy
    cannot be written); the caller then does not delete. An unreachable backup
    target does not fail the write: the line waits in the local copy.
    """

    journal: ErasureJournal
    key: ErasureKey
    audit: AuditSink
    writer: str

    def _record(self, kind: Kind, ref: str, sub: str, reason: str, cid: object) -> JournalEntry:
        return self.journal.record(kind, object_ref=ref, sub=sub, reason=reason, correlation_id=cid)

    def memory(
        self, sub: str, entry_id: int, *, reason: str, correlation_id: object = None
    ) -> JournalEntry:
        return self._record(Kind.ERASE, f"{MEMORY}:{entry_id}", sub, reason, correlation_id)

    def memory_all(self, sub: str, *, reason: str, correlation_id: object = None) -> JournalEntry:
        return self._record(Kind.ERASE_SUBJECT, MEMORY, sub, reason, correlation_id)

    def reminder(self, sub: str, rid: str, *, correlation_id: object = None) -> JournalEntry:
        return self._record(Kind.ERASE, f"reminder:{rid}", sub, PERSON_REQUEST, correlation_id)

    def reminders_all(
        self, sub: str, *, reason: str, correlation_id: object = None
    ) -> JournalEntry:
        return self._record(Kind.ERASE_SUBJECT, REMINDERS, sub, reason, correlation_id)

    def delivered(self, due: Due, *, correlation_id: object = None) -> JournalEntry:
        return self._record(Kind.DELIVERY, due.key, due.owner, "delivered", correlation_id)


LOG = logging.getLogger("assist.erasure")


def journal_file_problem(path: Path) -> str | None:
    """Why `path` is not the journal file the core handed to this service, or None.

    The core creates the file and binds it read-write into the writer services; a
    missing, linked or read-only file means the service runs without it, and a
    line written there would not reach the backup target.
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "is missing"
    except OSError as exc:
        return f"cannot be read ({exc.strerror})"
    if stat.S_ISLNK(st.st_mode):
        return "is a symbolic link"
    if not stat.S_ISREG(st.st_mode):
        return "is not a regular file"
    if not os.access(path, os.R_OK | os.W_OK):
        return "cannot be written by this service"
    return None


def eraser_from_env(
    env: Mapping[str, str], *, audit: AuditSink, writer: str = API_WRITER
) -> Eraser | None:
    """The journal of `ASSIST_ERASURE_*`; None when none of them is set.

    Target (the folder in which the core binds `<module>.jsonl`), local copy
    (volume `papaia-erasure`) and the key file `erasure-hmac` go together; one
    without the others is refused, so a deletion is never left without its line
    by a half-made setting. The mirror is optional. The start stops when the
    target folder holds no writable journal file of this module (the core's
    check of the module at its start). Without the folder nothing is bound, as
    with a core without the lifecycle profile: the lines wait in the local copy.
    """
    given = {
        "ASSIST_ERASURE_TARGET_DIR": env.get("ASSIST_ERASURE_TARGET_DIR", ""),
        "ASSIST_ERASURE_LOCAL_DIR": env.get("ASSIST_ERASURE_LOCAL_DIR", ""),
        "ASSIST_ERASURE_KEY_FILE": env.get("ASSIST_ERASURE_KEY_FILE", ""),
    }
    mirror = env.get("ASSIST_ERASURE_MIRROR_DIR", "")
    if not any(given.values()) and not mirror:
        return None
    for name, value in given.items():
        if not value:
            raise SystemExit(f"{name} is not set; the erasure journal needs {', '.join(given)}")
    try:
        key = ErasureKey.from_file(Path(given["ASSIST_ERASURE_KEY_FILE"]))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"ASSIST_ERASURE_KEY_FILE: {exc}") from None
    target = Path(given["ASSIST_ERASURE_TARGET_DIR"]) / f"{MODULE}.jsonl"
    if not os.path.lexists(target.parent):
        # Nothing is bound: the root file system is read-only, so the kit cannot
        # make the folder either and every line waits in the local copy.
        LOG.warning(
            "erasure journal %s is not bound (core without the lifecycle profile); lines"
            " stay in the local copy until the core binds it",
            target,
        )
    elif (problem := journal_file_problem(target)) is not None:
        raise SystemExit(
            f"ASSIST_ERASURE_TARGET_DIR: the journal {target} {problem}; the core creates it"
            " and binds it into the writer services (lifecycle profile, `papaia-ctl addon"
            " start`)"
        )
    journal = ErasureJournal(
        MODULE,
        key=key,
        target_dir=Path(given["ASSIST_ERASURE_TARGET_DIR"]),
        local_dir=Path(given["ASSIST_ERASURE_LOCAL_DIR"]),
        mirror_dir=Path(mirror) if mirror else None,
        audit=audit,
        writer=writer,
    )
    return Eraser(journal, key, audit, writer)


# -- the restored state ---------------------------------------------------------


class MemorySide(Protocol):
    async def memory(self, person: str) -> list[tuple[int, MemoryEntry]]: ...

    async def forget(self, person: str, entry_id: int) -> None: ...

    async def forget_all(self, person: str) -> int: ...


class SeqStore(Protocol):
    """The position of the journal applied to the restored database."""

    async def get(self) -> int: ...

    async def put(self, seq: int) -> None: ...


class _Owners(Protocol):
    async def owners(self) -> frozenset[str]: ...


@dataclass
class MemorySeq:
    """The position in a process; it travels with a copy of the stores."""

    value: int = 0

    async def get(self) -> int:
        return self.value

    async def put(self, seq: int) -> None:
        self.value = seq


@dataclass
class Restored:
    """What `erasure-replay` changes: memory, reminders and the applied position."""

    memory: MemorySide
    reminders: ReminderStore
    seq: SeqStore
    owners: Callable[[], Awaitable[frozenset[str]]]

    @classmethod
    def of_process(cls, memory: _Owners, reminders: _Owners, seq: MemorySeq) -> Restored:
        """The stores of one process (`MemoryShared`, `MemoryReminders`)."""

        async def owners() -> frozenset[str]:
            return await memory.owners() | await reminders.owners()

        return cls(memory, reminders, seq, owners)  # type: ignore[arg-type]


def _owner(entry: JournalEntry, key: ErasureKey, owners: Iterable[str]) -> str | None:
    return next((o for o in owners if key.matches(o, entry.subject_ref)), None)


async def _mark_delivered(
    target: Restored, owner: str, match: re.Match[str], now: datetime
) -> None:
    rid, due_at, attempt = match.group(1), match.group(2), int(match.group(3))
    r = await target.reminders.get(owner, rid)
    if r is None:
        return
    if attempt > 1:
        # A fallback after the backup: only its receipt, so its job settles.
        served = datetime.strptime(due_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        fallback = Due(r.id, owner, r.text, served, r.tz, False, attempt, r.recurrence)
        await target.reminders.delivered(fallback, channel=r.channel or "chat", now=now)
        return
    if stamp(r.due_at) != due_at or r.state not in DELIVERABLE:
        return
    due = Due(r.id, owner, r.text, r.due_at, r.tz, r.late, attempt, r.recurrence)
    # A repeating reminder goes on to its next moment, as after the first delivery.
    next_at = next_due(r.due_at, r.recurrence, ZoneInfo(r.tz), after=now)
    await target.reminders.delivered(due, channel=r.channel or "chat", now=now, next_at=next_at)


async def apply_entry(
    entry: JournalEntry,
    target: Restored,
    key: ErasureKey,
    now: datetime,
    owners: Iterable[str] | None = None,
) -> None:
    """Apply one line; idempotent. A line of another shape raises `UnknownEntryError`.

    `owners` are the persons of the restored state (read once per run); a line
    of anyone else changes nothing.
    """
    ref = entry.object_ref
    memory_one = _MEMORY_ENTRY.fullmatch(ref)
    reminder_one = _REMINDER.fullmatch(ref)
    delivery = _DELIVERY.fullmatch(ref)
    known = (
        (entry.kind is Kind.ERASE and (memory_one or reminder_one))
        or (entry.kind is Kind.ERASE_SUBJECT and ref in (MEMORY, REMINDERS))
        or (entry.kind is Kind.DELIVERY and delivery)
    )
    if not known:
        raise UnknownEntryError(f"seq {entry.seq}: {entry.kind.value} is not a line of {MODULE}")
    owner = _owner(entry, key, await target.owners() if owners is None else owners)
    if owner is None:
        # Nothing of that person came back with the restored state.
        return
    if memory_one:
        # Not in the restored state, or applied before.
        with contextlib.suppress(KeyError):
            await target.memory.forget(owner, int(memory_one.group(1)))
    elif reminder_one and entry.kind is Kind.ERASE:
        await target.reminders.delete(owner, reminder_one.group(1))
    elif ref == MEMORY:
        await target.memory.forget_all(owner)
    elif ref == REMINDERS:
        await target.reminders.erase(owner)
    elif delivery:
        await _mark_delivered(target, owner, delivery, now)


def _code(exc: BaseException) -> str:
    if isinstance(exc, JournalUnavailableError):
        return "PK-UPSTREAM-001"
    if isinstance(exc, (JournalCorruptError, JournalConflictError, JournalGapError)):
        return "PK-CONFLICT-001"
    return "PK-INTERNAL-001"


async def erasure_replay(
    eraser: Eraser,
    target: Restored,
    *,
    trigger: ReplayTrigger,
    now: datetime,
    correlation_id: object = None,
) -> ReplayResult:
    """The module action `erasure-replay`: one `erasure_replayed` audit row per run.

    The kit checks order and gaps over the whole journal before anything is
    applied; a damaged or partial journal is refused as a whole. A line that
    fails stops the run with `ReplayError`; the lines before it stay applied
    and their position is stored, so the next run continues there.
    """
    cid = accept_correlation_id(correlation_id)
    applied_seq = await target.seq.get()
    pending: list[JournalEntry] = []
    last, applied = applied_seq, 0
    try:
        read = eraser.journal.entries(correlation_id=cid)
        result = replay(
            read.entries, applied_seq=applied_seq, handler=pending.append, trigger=trigger
        )
        # A line only removes persons from the state, so the list holds for the run.
        owners = await target.owners() if pending else frozenset()
        for entry in pending:
            try:
                await apply_entry(entry, target, eraser.key, now, owners)
            except Exception as exc:
                raise ReplayError(last_seq=last, failed_seq=entry.seq) from exc
            await target.seq.put(entry.seq)
            last, applied = entry.seq, applied + 1
        if not read.provisional:
            eraser.journal.acknowledge_renumbering(correlation_id=cid)
    except Exception as exc:
        # The same row with the error code and the lines applied before the failure.
        failed = ReplayResult(trigger=trigger, applied=0, last_seq=last)
        row = erasure_replayed_event(
            failed, module=MODULE, writer=eraser.writer, correlation_id=cid, service_account=CALLER
        )
        eraser.audit(
            {**row, "result": "error", "error_code": _code(exc), "detail": {"count": applied}}
        )
        raise
    eraser.audit(
        erasure_replayed_event(
            result, module=MODULE, writer=eraser.writer, correlation_id=cid, service_account=CALLER
        )
    )
    return result


# -- post-restore -----------------------------------------------------------------


class Holds(Protocol):
    async def hold_occasions(self, now: datetime) -> int: ...

    async def catch_up(self, now: datetime) -> int: ...


async def post_restore(
    reminders: Holds,
    *,
    now: datetime,
    audit: AuditSink | None = None,
    writer: str = API_WRITER,
    correlation_id: object = None,
) -> dict[str, int]:
    """The module action `post-restore`: counts only, one `post_restore_applied` row.

    The delegations of the persons are not valid after a restore (ISB-P05);
    reminders by occasion wait as `angehalten` until the person renews hers.
    Reminders by time need no delegation and stay planned (ASS-19-A4). Their
    open jobs for a due time before `now` deliver once, as caught up and
    without a fallback (ASS-19-A3); the count is of reminders.
    """
    counts = {
        "reminders_held": await reminders.hold_occasions(now),
        "reminders_caught_up": await reminders.catch_up(now),
    }
    if audit is not None:
        audit(
            {
                "event": "post_restore_applied",
                "correlation_id": accept_correlation_id(correlation_id),
                "writer": writer,
                "role": "server",
                "identity_kind": "service",
                "service_account": CALLER,
                "object_ref": {"type": "erasure_journal", "id": MODULE},
                "result": "allowed",
                "error_code": None,
                "detail": {"count": sum(counts.values())},
            }
        )
    return counts
