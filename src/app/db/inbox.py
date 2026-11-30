"""Inbox of assist-core in assist-db (NF-09): taken events wait here until handled.

One connection per call: the inbox outlives event loops and process restarts,
and the inlet's rate is small against the cost of a connection.
"""

from __future__ import annotations

import json
from typing import Any

import asyncpg


class DbInbox:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def put(self, event: dict[str, Any]) -> bool:
        """Store a taken event; False if (source, id) is there already."""
        con = await asyncpg.connect(self.dsn)
        try:
            status = await con.execute(
                "INSERT INTO assist.inbox (source, id, type, body) VALUES ($1, $2, $3, $4) "
                "ON CONFLICT (source, id) DO NOTHING",
                event["source"],
                event["id"],
                event["type"],
                json.dumps(event),
            )
        finally:
            await con.close()
        return bool(status.endswith(" 1"))

    async def pending(self) -> list[dict[str, Any]]:
        con = await asyncpg.connect(self.dsn)
        try:
            rows = await con.fetch(
                "SELECT body FROM assist.inbox WHERE state = 'open' ORDER BY received_at"
            )
        finally:
            await con.close()
        return [json.loads(r["body"]) for r in rows]

    async def backlog(self) -> int:
        con = await asyncpg.connect(self.dsn)
        try:
            return int(await con.fetchval("SELECT count(*) FROM assist.inbox WHERE state = 'open'"))
        finally:
            await con.close()

    async def done(self, source: str, event_id: str) -> None:
        """Mark handled and drop the content: only the key stays, for deduplication."""
        con = await asyncpg.connect(self.dsn)
        try:
            await con.execute(
                "UPDATE assist.inbox SET state = 'done', done_at = now(), body = '{}'::jsonb "
                "WHERE source = $1 AND id = $2",
                source,
                event_id,
            )
        finally:
            await con.close()
