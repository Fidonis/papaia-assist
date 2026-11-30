"""The kit's audit writer on assist-db (GV-01, PLT-19; ADR 0051).

`assist.audit_outbox` and `assist.audit_outbox_state` are the kit's outbox
tables (`outbox_ddl("postgres")`, migration 0027). A service appends a
`papaia.audit/1` row with `AsyncAuditWriter.write` inside the transaction of
the effect it records: both commit or neither. assist-api runs the one
delivery loop of the module: it sends the rows in `source_seq` order to
`papaia-audit` over mutual TLS with its client certificate of the platform
PKI and deletes a row only after it was acknowledged.

The kit's statements are written for DB-API drivers (`%s`, unqualified
table names); `_statement` turns them into asyncpg's numbered parameters on
the tables of the schema `assist`. Values always travel as parameters.
"""

from __future__ import annotations

import asyncio
import itertools
import os
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import asyncpg
from papaia_kit.audit.transport import (
    INGEST_URL,
    AsyncIngestTransport,
    HttpsIngestTransport,
    IngestError,
    ThreadedIngestTransport,
)
from papaia_kit.audit.writer import AsyncAuditWriter

_TABLE = re.compile(r"\baudit_outbox(?:_state)?\b")


def _statement(sql: str) -> str:
    counter = itertools.count(1)
    qualified = _TABLE.sub(lambda m: f"assist.{m.group(0)}", sql)
    return re.sub(r"%s", lambda _: f"${next(counter)}", qualified)


class _Rows:
    def __init__(self, rows: Sequence[asyncpg.Record]) -> None:
        self._rows = [tuple(r) for r in rows]

    async def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class PgConnection:
    """The kit's `AsyncConnection` on an asyncpg connection.

    Inside the caller's transaction `commit` does nothing: the caller commits
    the effect and the row together. Outside one, every statement commits on
    its own, which is what the delivery needs.
    """

    def __init__(self, con: asyncpg.Connection) -> None:
        self._con = con

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> _Rows:
        return _Rows(await self._con.fetch(_statement(sql), *params))

    async def commit(self) -> None:
        return None


class _NotHere:
    """The transport of a service that only appends; assist-api delivers."""

    async def send(self, body: bytes) -> bytes:
        del body
        raise IngestError("unreachable", "this service does not deliver")


def _connector(dsn: str) -> Callable[[], AbstractAsyncContextManager[PgConnection]]:
    @asynccontextmanager
    async def connect() -> AsyncIterator[PgConnection]:
        con = await asyncpg.connect(dsn)
        try:
            yield PgConnection(con)
        finally:
            await con.close()

    return connect


class Outbox:
    """Appends rows in the caller's transaction; delivers when built with a transport."""

    def __init__(self, dsn: str, transport: AsyncIngestTransport | None = None) -> None:
        self.delivers = transport is not None
        self.writer = AsyncAuditWriter(_connector(dsn), transport or _NotHere(), dialect="postgres")

    async def append(self, con: asyncpg.Connection, event: Mapping[str, Any]) -> int:
        """One row in the open transaction of `con`; an invalid event raises before writing."""
        return await self.writer.write(PgConnection(con), event)

    async def run(self, stop: asyncio.Event) -> None:
        if not self.delivers:
            raise RuntimeError("only assist-api delivers the outbox")
        await self.writer.run(stop)


def delivering_outbox(env: Mapping[str, str], pki_dir: str | None) -> Outbox | None:
    """assist-api's outbox with the transport to papaia-audit, or None without the PKI.

    Without `PAPAIA_PKI_DIR` there is no client certificate: the rows wait in
    the outbox (its depth grows) until the PKI is set, and nothing is lost.
    """
    dsn = env.get("ASSIST_DB_DSN", "")
    if not dsn or not pki_dir:
        return None
    transport = HttpsIngestTransport(
        cert_file=os.path.join(pki_dir, "client.crt"),
        key_file=os.path.join(pki_dir, "client.key"),
        ca_file=os.path.join(pki_dir, "ca.crt"),
        url=env.get("PAPAIA_AUDIT_INGEST_URL", "") or INGEST_URL,
    )
    return Outbox(dsn, ThreadedIngestTransport(transport))
