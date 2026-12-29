"""Audit rows without a transaction of their own, on their way to papaia-audit (ADR 0051).

A memory operation writes its row in the transaction of its effect
(`Outbox.append`). The other rows of the module (a delegation granted, redeemed,
lost or revoked, a release of a tool, a confirmed call, a stop, a session) belong
to no transaction of assist-db. Each is a line of the container log first; this
queue then appends it to the same outbox, from which assist-api delivers.

A request never waits for the queue and never fails with it: `put` only hands the
row over, and one thread of the process writes. While assist-db does not answer,
the thread tries again; a row the full queue does not take, one the database
refuses, or one that is left when the process ends (`close_all`), stays in the
container log only, and the log says so.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from typing import Any

import asyncpg
from papaia_kit.audit import AuditEventError

from app.db.audit_outbox import Outbox

SIZE = 1000
RETRY_S = 5.0
CLOSE_S = 5.0
TIMEOUT_S = 10.0

log = logging.getLogger("assist.audit")

Connect = Callable[[], Awaitable[Any]]

# The queues of this process that started to write.
_open: list[AuditQueue] = []


def close_all() -> None:
    """Before the process ends: write what waits, or say that it did not arrive."""
    while _open:
        _open.pop().close()


class AuditQueue:
    """Hands audit rows to the outbox in the background, in their order."""

    def __init__(
        self,
        dsn: str,
        *,
        size: int = SIZE,
        retry_s: float = RETRY_S,
        connect: Connect | None = None,
    ) -> None:
        self._outbox = Outbox(dsn)
        self._connect = connect or (
            lambda: asyncpg.connect(dsn, timeout=TIMEOUT_S, command_timeout=TIMEOUT_S)
        )
        self._rows: queue.Queue[dict[str, Any] | None] = queue.Queue(size)
        self._retry_s = retry_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._full = False

    def put(self, row: Mapping[str, Any]) -> None:
        """Take one row; returns at once."""
        # The outbox gives every row its own number over all writers of the module.
        event = {k: v for k, v in row.items() if k != "source_seq"}
        try:
            self._rows.put_nowait(event)
        except queue.Full:
            if not self._full:
                log.warning("the audit queue is full: further rows are in this log only")
            self._full = True
            return
        self._full = False
        with self._lock:
            if self._thread is None and not self._stop.is_set():
                self._thread = threading.Thread(
                    target=lambda: asyncio.run(self._write()), name="audit-queue", daemon=True
                )
                self._thread.start()
                _open.append(self)

    def close(self, timeout: float = CLOSE_S) -> None:
        """Write what waits, at most `timeout` seconds; the rest is in the log only."""
        with self._lock:
            thread, stopped = self._thread, self._stop.is_set()
            self._stop.set()
        if thread is None or stopped:
            return
        with suppress(queue.Full):  # the thread also sees the stop at an empty queue
            self._rows.put_nowait(None)
        thread.join(timeout)
        left = sum(1 for row in list(self._rows.queue) if row is not None)
        if left or thread.is_alive():
            log.warning("audit rows left at the end: %d are in this log only", left)

    async def _write(self) -> None:
        con: Any = None
        waiting = False
        while True:
            try:
                row = self._rows.get(timeout=1.0)
            except queue.Empty:
                if self._stop.is_set():
                    break
                continue
            if row is None:
                break
            while True:
                try:
                    if con is None:
                        con = await self._connect()
                    async with con.transaction():
                        await self._outbox.append(con, row)
                except AuditEventError as exc:
                    # The kit's message names fields, never values.
                    log.warning("an audit row does not fit the format: %s", exc)
                except (
                    ValueError,  # text no encoding takes, before it reaches the database
                    asyncpg.DataError,
                    asyncpg.IntegrityConstraintViolationError,
                ) as exc:
                    # Trying again cannot help, and the next rows would wait for ever.
                    log.warning("an audit row cannot be stored: %s", type(exc).__name__)
                except Exception as exc:  # noqa: BLE001 - whatever fails, the thread goes on
                    if not waiting:
                        log.warning("audit rows wait for assist-db: %s", type(exc).__name__)
                    waiting = True
                    await _closed(con)
                    con = None
                    if self._stop.wait(self._retry_s):
                        log.warning("an audit row is in this log only: assist-db is away")
                        return
                    continue
                if waiting:
                    log.info("audit rows reach assist-db again")
                waiting = False
                break
        await _closed(con)


async def _closed(con: Any) -> None:
    if con is not None:
        with suppress(OSError, asyncpg.PostgresError, asyncpg.InterfaceError):
            await con.close(timeout=1)
