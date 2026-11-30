"""The count of test messages for the chat window in assist-db (F-ASS-15, MF-12; migration 0041).

`assist.channel_tests` holds one digest of the person and the time of each
accepted test message, nothing else. Rows older than the window are deleted
on every count; the advisory lock of the transaction serialises the calls of
one person, so two at once never both pass the limit.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import asyncpg

from app.core.channel_test import WINDOW_S, mark, wait_s


class DbChannelTests:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def take(self, person: str, now: datetime) -> int | None:
        key = mark(person)
        since = now - timedelta(seconds=WINDOW_S)
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", key)
                await con.execute("DELETE FROM assist.channel_tests WHERE at <= $1", since)
                rows = await con.fetch(
                    "SELECT at FROM assist.channel_tests WHERE mark = $1 AND at > $2",
                    key,
                    since,
                )
                wait = wait_s([r["at"] for r in rows], now)
                if wait is None:
                    await con.execute(
                        "INSERT INTO assist.channel_tests (mark, at) VALUES ($1, $2)", key, now
                    )
        finally:
            await con.close()
        return wait
