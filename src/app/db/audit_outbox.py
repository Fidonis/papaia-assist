"""The kit's audit writer on assist-db (GV-01, PLT-19; ADR 0051).

`assist.audit_outbox` and `assist.audit_outbox_state` are the kit's outbox
tables (`outbox_ddl("postgres")`, migration 0027). A service appends a
`papaia.audit/1` row with `AsyncAuditWriter.write` inside the transaction of
the effect it records: both commit or neither. assist-api runs the one
delivery loop of the module: it sends the rows in `source_seq` order to
`papaia-audit` over mutual TLS with the audit client certificate the core
issues for the source `papaia-assist` from the ingest CA of papaia-audit
(`ASSIST_AUDIT_CLIENT_DIR`), and deletes a row only after it was
acknowledged. papaia-audit takes no certificate of the platform PKI.

The kit's statements are written for DB-API drivers (`%s`, unqualified
table names); `_statement` turns them into asyncpg's numbered parameters on
the tables of the schema `assist`. Values always travel as parameters.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import asyncpg
from papaia_kit.audit.transport import (
    INGEST_URL,
    AsyncIngestTransport,
    HttpsIngestTransport,
    IngestError,
)
from papaia_kit.audit.writer import AsyncAuditWriter

# The module's audit source at papaia-audit: the common name of the client
# certificate the core issues for it. papaia-audit takes the source from that
# certificate and stores a row only when the part of its writer before the
# first "/" is the same source, so every writer of the module starts with it.
AUDIT_SOURCE = "papaia-assist"
# assist-api's copy of the folder the core writes for the source
# (`infra/audit/clients/papaia-assist`): the client certificate and key of the
# ingest CA, and that CA, against which the server is checked.
AUDIT_CLIENT_ENV = "ASSIST_AUDIT_CLIENT_DIR"
AUDIT_CLIENT_FILES = ("ca.crt", "client.crt", "client.key")
INGEST_URL_ENV = "PAPAIA_AUDIT_INGEST_URL"
# The detail of a delivery that cannot open TLS for want of these files
# (IngestError "tls"); the kit's writer logs it at every attempt.
CLIENT_MISSING = "audit_client_missing"
CLIENT_UNUSABLE = "audit_client_unusable"

log = logging.getLogger("assist.audit")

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


def _ingest_url(url: str) -> str:
    """The kit transport's rules for the address, checked at the start already,
    while the certificate may still be missing: https only, a host, no user
    information, no query or fragment."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ValueError("audit ingest requires an https URL; plaintext is refused")
    if not parts.hostname or parts.username or parts.password:
        raise ValueError("audit ingest URL needs a host and no user information")
    if parts.query or parts.fragment:
        raise ValueError("audit ingest URL must not carry a query or fragment")
    return url


def _stamp(path: Path) -> tuple[int, int, int]:
    """What changes when a file is replaced or rewritten."""
    found = path.stat()
    return found.st_ino, found.st_mtime_ns, found.st_size


# The state of a transport that has not looked at its folder yet.
_UNCHECKED = "unchecked"


class AuditClientTransport:
    """The transport to the ingest of papaia-audit with the module's audit
    client folder (`ASSIST_AUDIT_CLIENT_DIR`).

    The kit's transport makes the call: https only, the server checked against
    `ca.crt` of the folder (the core's ingest CA) with its host name,
    `client.crt` always presented. The files are read at the first delivery
    and again whenever one of them changes, so a certificate the core issues
    or replaces later is used as soon as assist-audit-init has copied it, at
    the next start of the add-on, without restarting assist-api. Without
    usable files a delivery fails with `IngestError` "tls" and the detail
    `CLIENT_MISSING` or `CLIENT_UNUSABLE`: the kit keeps the rows in the
    outbox and logs the reason at every attempt.
    """

    def __init__(self, directory: Path, url: str = INGEST_URL) -> None:
        self.directory = directory
        self.url = _ingest_url(url)
        self._loaded: tuple[tuple[int, int, int], ...] | None = None
        self._transport: HttpsIngestTransport | None = None
        self._reported: str | None = _UNCHECKED

    def _paths(self) -> list[Path]:
        return [self.directory / name for name in AUDIT_CLIENT_FILES]

    def _failed(self, detail: str) -> IngestError:
        self._loaded, self._transport = None, None
        self._report(detail)
        return IngestError("tls", detail)

    def _current(self) -> HttpsIngestTransport:
        ca, cert, key = self._paths()
        try:
            stamp = (_stamp(ca), _stamp(cert), _stamp(key))
        except OSError:
            raise self._failed(CLIENT_MISSING) from None
        if self._transport is None or stamp != self._loaded:
            try:
                self._transport = HttpsIngestTransport(
                    cert_file=cert, key_file=key, ca_file=ca, url=self.url
                )
            except ValueError:
                # The kit's message names no file content; this one names none either.
                raise self._failed(CLIENT_UNUSABLE) from None
            self._loaded = stamp
        self._report(None)
        return self._transport

    def _report(self, problem: str | None) -> None:
        """One line per change of the state, so the log of a long wait names
        the cause once and the kit's lines name it at every attempt."""
        if problem == self._reported:
            return
        self._reported = problem
        if problem is None:
            log.info("audit rows go to %s with the certificate in %s", self.url, self.directory)
        elif problem == CLIENT_MISSING:
            missing = [path.name for path in self._paths() if not path.is_file()]
            log.warning(
                "audit client certificate of %s missing (%s in %s): the audit rows wait in"
                " the outbox until the core issues it",
                AUDIT_SOURCE,
                ", ".join(missing) or "folder unreadable",
                self.directory,
            )
        else:
            log.warning(
                "audit client certificate of %s in %s cannot be loaded: the audit rows wait"
                " in the outbox",
                AUDIT_SOURCE,
                self.directory,
            )

    def check(self) -> str | None:
        """Read the folder now: None when the certificate can be used, else the
        detail a delivery would fail with."""
        try:
            self._current()
        except IngestError as error:
            return error.detail
        return None

    def send_now(self, body: bytes) -> bytes:
        """One batch, blocking; the files are read again when one changed."""
        return self._current().send(body)

    async def send(self, body: bytes) -> bytes:
        return await asyncio.to_thread(self.send_now, body)


def delivering_outbox(env: Mapping[str, str]) -> Outbox | None:
    """assist-api's outbox with the transport to papaia-audit, or None without
    the database or the folder setting.

    The folder is read now, so the log names missing files at the start, not
    only once a row waits. Missing or unusable files do not stop the start:
    the rows wait in the outbox (its depth grows) until the core issues the
    certificate, and nothing is lost. An address that is not https does: it
    is a mistake of the setup, not a state that heals.
    """
    dsn = env.get("ASSIST_DB_DSN", "")
    folder = env.get(AUDIT_CLIENT_ENV, "").strip()
    if not dsn:
        return None
    if not folder:
        log.warning("%s is not set: the audit rows wait in the outbox", AUDIT_CLIENT_ENV)
        return None
    transport = AuditClientTransport(
        Path(folder), env.get(INGEST_URL_ENV, "").strip() or INGEST_URL
    )
    transport.check()
    return Outbox(dsn, transport)
