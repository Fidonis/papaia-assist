"""The chat window's conversation in assist-db (ADR 0020, migrations 0010 and 0017).

Every statement runs in a transaction that names the person first: the row
rule of migration 0017 then shows, writes and deletes only that person's rows
(ADR 0040). assist-api writes; assist-core connects with its own role and only
reads, for the history at the model call.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg

from app.channels.web import DELIVERY_PREFIXES, ChatLine, NewLines, Sender
from app.core.retention import CHAT_LINES_KEPT

KEEP = CHAT_LINES_KEPT  # lines per person; older ones go when a new one arrives
# Ids of shown deliveries of Flow: its operator may send one again for days.
NOTICE_ID_DAYS = 30
# Modules whose notices the window shows; the check of migration 0031 holds the same list.
ORIGINS = ("flow", "studio")
_PRUNE = (
    "DELETE FROM assist.web_chat_lines WHERE person = $1 AND seq <= ("
    " SELECT seq FROM assist.web_chat_lines WHERE person = $1"
    " ORDER BY seq DESC OFFSET $2 LIMIT 1)"
)


class DbWebChat:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        # Woken once a line is committed; only assist-api writes lines (ASS-42-A2).
        self.new_lines = NewLines()

    @asynccontextmanager
    async def _as(self, person: str) -> AsyncIterator[asyncpg.Connection]:
        """A connection in a transaction of `person` alone (row rule, AR-10)."""
        if not person:
            raise ValueError("a conversation always has its person")
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute("SELECT set_config('assist.principal', $1, true)", person)
                yield con
        finally:
            await con.close()

    async def add(self, person: str, sender: Sender, text: str, key: str) -> ChatLine | None:
        async with self._as(person) as con:
            row = await con.fetchrow(
                "INSERT INTO assist.web_chat_lines (person, sender, body, key)"
                " VALUES ($1, $2, $3, $4) ON CONFLICT (key) DO NOTHING"
                " RETURNING seq, extract(epoch FROM at)::bigint AS at",
                person,
                sender,
                text,
                key,
            )
            await con.execute(_PRUNE, person, KEEP)
        if row is None:
            return None
        self.new_lines.wake(person)
        return ChatLine(int(row["seq"]), sender, text, int(row["at"]))

    async def notice(  # noqa: PLR0913 - one notice with its parts
        self,
        person: str,
        title: str,
        link: str,
        delivery: str,
        facts: dict[str, str],
        *,
        origin: str = "flow",
    ) -> ChatLine | None:
        """Id of the delivery, line and journal entry in one step (ADR 0034, ADR 0069).

        The ids of shown deliveries are kept per sending module (migration 0031).
        """
        if origin not in ORIGINS:
            raise ValueError("a notice comes from a known module")
        async with self._as(person) as con:
            await con.execute(
                "DELETE FROM assist.flow_notices WHERE at < now() - make_interval(days => $1)",
                NOTICE_ID_DAYS,
            )
            first = await con.fetchval(
                "INSERT INTO assist.flow_notices (origin, delivery, person) VALUES ($1, $2, $3)"
                " ON CONFLICT (origin, delivery) DO NOTHING RETURNING 1",
                origin,
                delivery,
                person,
            )
            if first is None:
                return None
            row = await con.fetchrow(
                "INSERT INTO assist.web_chat_lines (person, sender, body, key, link)"
                " VALUES ($1, 'notice', $2, $3, $4)"
                " RETURNING seq, extract(epoch FROM at)::bigint AS at",
                person,
                title,
                f"{origin}:{delivery}",
                link,
            )
            await con.execute(_PRUNE, person, KEEP)
            # The chain names the delivery, never the title (SE-52).
            await con.execute(
                "SELECT assist.gov_append($1, $2, $3, $4::jsonb)",
                f"{origin}.notice",
                person,
                origin,
                json.dumps(facts),
            )
        self.new_lines.wake(person)
        return ChatLine(
            int(row["seq"]), "notice", title, int(row["at"]), link, f"{origin}:{delivery}"
        )

    async def lines(self, person: str, *, after: int = 0) -> list[ChatLine]:
        async with self._as(person) as con:
            rows = await con.fetch(
                "SELECT seq, sender, body, link, key, extract(epoch FROM at)::bigint AS at"
                " FROM assist.web_chat_lines WHERE person = $1 AND seq > $2 ORDER BY seq",
                person,
                after,
            )
        return [
            ChatLine(int(r["seq"]), r["sender"], r["body"], int(r["at"]), r["link"], r["key"])
            for r in rows
        ]

    async def clear(self, person: str) -> None:
        """The person deletes her conversation; the ids of shown notices stay (no content)."""
        async with self._as(person) as con:
            await con.execute("DELETE FROM assist.web_chat_lines WHERE person = $1", person)
            await con.execute("DELETE FROM assist.web_chat_waiting WHERE person = $1", person)

    async def set_waiting(self, person: str, *, on: bool) -> None:
        async with self._as(person) as con:
            if on:
                await con.execute(
                    "INSERT INTO assist.web_chat_waiting (person) VALUES ($1)"
                    " ON CONFLICT (person) DO UPDATE SET since = now()",
                    person,
                )
            else:
                await con.execute("DELETE FROM assist.web_chat_waiting WHERE person = $1", person)

    async def waiting(self, person: str) -> bool:
        async with self._as(person) as con:
            # A turn ends within its time limit; an older mark is a lost answer.
            return bool(
                await con.fetchval(
                    "SELECT 1 FROM assist.web_chat_waiting WHERE person = $1"
                    " AND since > now() - interval '15 minutes'",
                    person,
                )
            )

    async def unread(self, person: str) -> list[int]:
        async with self._as(person) as con:
            rows = await con.fetch(
                "SELECT seq FROM assist.web_chat_lines WHERE person = $1 AND read_at IS NULL"
                " AND key LIKE ANY($2::text[]) ORDER BY seq",
                person,
                [f"{prefix}%" for prefix in DELIVERY_PREFIXES],
            )
        return [int(r["seq"]) for r in rows]

    async def mark_read(self, person: str, upto: int) -> None:
        async with self._as(person) as con:
            await con.execute(
                "UPDATE assist.web_chat_lines SET read_at = now()"
                " WHERE person = $1 AND seq <= $2 AND read_at IS NULL",
                person,
                upto,
            )
