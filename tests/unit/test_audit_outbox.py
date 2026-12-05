"""The kit's audit writer on asyncpg (GV-01, PLT-19; ADR 0051).

The kit's statements run with numbered parameters on the tables of the
schema `assist`; a row is appended in the caller's transaction and nothing
is committed by the writer. Only assist-api delivers, and only with the
audit client certificate the core issues for the source papaia-assist from
the ingest CA of papaia-audit (`ASSIST_AUDIT_CLIENT_DIR`), never with one of
the platform PKI. Without it assist-api starts and the rows wait in the
outbox. The handshake tests run against a local TLS server that stands in
for the ingest and keeps its rule that a row's writer names the source of
the client certificate.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import http.server
import ipaddress
import json
import logging
import shutil
import ssl
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import asyncpg
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from papaia_kit.audit import AuditEventError
from papaia_kit.audit.outbox import OutboxStatements, prepare_row
from papaia_kit.audit.transport import INGEST_URL, IngestError

from app.auth import audit
from app.core import memory_log as ml
from app.db.audit_outbox import (
    AUDIT_CLIENT_ENV,
    AUDIT_CLIENT_FILES,
    AUDIT_SOURCE,
    CLIENT_MISSING,
    CLIENT_UNUSABLE,
    AuditClientTransport,
    Outbox,
    _statement,
    delivering_outbox,
)
from app.ops import erasure
from app.services import main


class FakeCon:
    """Answers the kit's statements as assist-db would; records what it was sent."""

    def __init__(self) -> None:
        self.seq = 0
        self.sent: list[tuple[str, tuple[Any, ...]]] = []
        self.rows: dict[int, tuple[str, str]] = {}

    async def fetch(self, sql: str, *params: Any) -> list[tuple[Any, ...]]:
        self.sent.append((sql, params))
        if sql.startswith("UPDATE assist.audit_outbox_state"):
            self.seq += 1
            return [(self.seq,)]
        if sql.startswith("INSERT INTO assist.audit_outbox "):
            self.rows[params[0]] = (params[1], params[2])
            return []
        raise AssertionError(sql)


def test_the_kits_statements_get_numbered_parameters_on_the_schema() -> None:
    sql = OutboxStatements.for_dialect("postgres")
    assert _statement(sql.insert) == (
        "INSERT INTO assist.audit_outbox (source_seq, created_at, body) VALUES ($1, $2, $3)"
    )
    assert _statement(sql.next_seq).startswith(
        "UPDATE assist.audit_outbox_state SET last_source_seq"
    )
    assert _statement(sql.select_batch).endswith(
        "FROM assist.audit_outbox ORDER BY source_seq LIMIT $1"
    )
    assert _statement(sql.delete) == "DELETE FROM assist.audit_outbox WHERE source_seq = $1"


@pytest.mark.req("SE-52")
def test_a_row_is_appended_with_a_gapless_number_and_a_bad_one_writes_nothing() -> None:
    con = FakeCon()
    outbox = Outbox("postgresql://unused")
    note = ml.by_person(
        ml.CHANGED, sub="anna", azp="papaia-me", correlation_id="c", at=1.8e9, entry="4"
    )
    assert asyncio.run(outbox.append(con, note.event)) == 1
    assert asyncio.run(outbox.append(con, note.event)) == 2
    assert sorted(con.rows) == [1, 2]
    with pytest.raises(AuditEventError):
        asyncio.run(outbox.append(con, {**note.event, "text": "Inhalt"}))
    assert sorted(con.rows) == [1, 2] and con.seq == 2
    assert not any("COMMIT" in sql.upper() for sql, _ in con.sent)


@pytest.mark.req("SE-52")
def test_a_service_that_only_appends_never_delivers() -> None:
    with pytest.raises(RuntimeError):
        asyncio.run(Outbox("postgresql://unused").run(asyncio.Event()))


# -- delivery with the core's audit certificate -------------------------------------------

KIT_LOG = "papaia_kit.audit.writer"
NOW = dt.datetime.now(dt.UTC)


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


class Ca:
    """A throwaway stand-in for the core's ingest CA of papaia-audit."""

    def __init__(self, cn: str = "papaia-audit ingest CA") -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cert = (
            x509.CertificateBuilder()
            .subject_name(_name(cn))
            .issuer_name(_name(cn))
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW - dt.timedelta(minutes=1))
            .not_valid_after(NOW + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self.key.public_key()), critical=False
            )
            .sign(self.key, hashes.SHA256())
        )
        self.pem = self.cert.public_bytes(serialization.Encoding.PEM)

    def leaf(self, cn: str, *, server: bool) -> tuple[bytes, bytes, int]:
        """Certificate and key (PEM) and the serial number; a server is named by its IP."""
        key = ec.generate_private_key(ec.SECP256R1())
        usage = ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH
        builder = (
            x509.CertificateBuilder()
            .subject_name(_name(cn))
            .issuer_name(self.cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW - dt.timedelta(minutes=1))
            .not_valid_after(NOW + dt.timedelta(days=1))
            .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()),
                critical=False,
            )
        )
        if server:
            address = x509.IPAddress(ipaddress.ip_address(cn))
            builder = builder.add_extension(x509.SubjectAlternativeName([address]), critical=False)
        cert = builder.sign(self.key, hashes.SHA256())
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        return cert.public_bytes(serialization.Encoding.PEM), pem, cert.serial_number


def _client_folder(folder: Path, ca: Ca, ca_file: Ca | None = None) -> int:
    """The three files as the core issues them for papaia-assist (the key 0600),
    put in place as a whole the way assist-audit-init does: a new folder
    renamed over the old one. Returns the serial number of the certificate."""
    cert, key, serial = ca.leaf(AUDIT_SOURCE, server=False)
    staged = folder.with_name(folder.name + ".new")
    staged.mkdir()
    (staged / "ca.crt").write_bytes((ca_file or ca).pem)
    (staged / "client.crt").write_bytes(cert)
    (staged / "client.key").write_bytes(key)
    (staged / "client.key").chmod(0o600)
    if folder.exists():
        shutil.rmtree(folder)
    staged.rename(folder)
    return serial


class Ingest:
    """A stand-in for the ingest of papaia-audit on 127.0.0.1: a server
    certificate of the ingest CA, a client certificate of that CA required.
    Like papaia-audit it stores a row only while the part of its writer
    before the first "/" is the source of the client certificate, and
    acknowledges the stored rows in order."""

    def __init__(self, ca: Ca, folder: Path) -> None:
        cert, key, _ = ca.leaf("127.0.0.1", server=True)
        folder.mkdir()
        (folder / "server.crt").write_bytes(cert)
        (folder / "server.key").write_bytes(key)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / "server.crt", folder / "server.key")
        context.load_verify_locations(cadata=ca.pem.decode("ascii"))
        context.verify_mode = ssl.CERT_REQUIRED
        self.stored: list[dict[str, Any]] = []
        # (common name, serial number) of the client certificate of each call.
        self.clients: list[tuple[str, int]] = []
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}/v1/ingest"

    def _handler(self) -> type[http.server.BaseHTTPRequestHandler]:
        ingest = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - the name http.server calls
                peer: dict[str, Any] = dict(
                    cast(ssl.SSLSocket, self.connection).getpeercert() or {}
                )
                subject = {key: value for part in peer["subject"] for key, value in part}
                source = str(subject["commonName"])
                ingest.clients.append((source, int(peer["serialNumber"], 16)))
                body = self.rfile.read(int(self.headers["Content-Length"]))
                acknowledged = []
                for line in body.splitlines():
                    row = json.loads(line)
                    if str(row["writer"]).split("/", 1)[0] != source:
                        break
                    ingest.stored.append(row)
                    acknowledged.append(
                        {"source_seq": row["source_seq"], "seq": len(ingest.stored)}
                    )
                answer = json.dumps({"acknowledged": acknowledged}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_args: Any) -> None:
                return None

        return Handler

    @contextmanager
    def running(self) -> Iterator[Ingest]:
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.server.shutdown()
            self.server.server_close()
            thread.join()


class Store:
    """`assist.audit_outbox` in memory behind the kit's statements, as asyncpg
    gets them; stands in for the connection of the delivery."""

    def __init__(self) -> None:
        self.bodies: dict[int, str] = {}

    def add(self, *events: dict[str, Any]) -> None:
        for event in events:
            seq = max(self.bodies, default=0) + 1
            self.bodies[seq] = prepare_row(event, seq)[1]

    async def fetch(self, sql: str, *params: Any) -> list[tuple[Any, ...]]:
        if sql.startswith("SELECT source_seq, body FROM assist.audit_outbox"):
            return [(seq, self.bodies[seq]) for seq in sorted(self.bodies)][: int(params[0])]
        if sql.startswith("DELETE FROM assist.audit_outbox"):
            self.bodies.pop(int(params[0]), None)
            return []
        raise AssertionError(sql)

    async def close(self) -> None:
        return None


def _env(folder: Path, **more: str) -> dict[str, str]:
    dsn = "postgresql://assist_api@assist-db/assist"
    return {"ASSIST_DB_DSN": dsn, AUDIT_CLIENT_ENV: str(folder), **more}


def _event(service: str | None = None) -> dict[str, Any]:
    """A row of the person (writer assist-api) or of a service acting for her."""
    if service:
        note = ml.by_service(ml.USED, person="anna", service=service, correlation_id="c", at=1.8e9)
    else:
        note = ml.by_person(ml.CHANGED, sub="anna", azp="papaia-me", correlation_id="c", at=1.8e9)
    return dict(note.event)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> Store:
    found = Store()

    async def connect(dsn: str) -> Store:
        del dsn
        return found

    monkeypatch.setattr(asyncpg, "connect", connect)
    return found


def _deliver(outbox: Outbox | None) -> Any:
    assert outbox is not None and outbox.delivers
    return asyncio.run(outbox.writer.deliver_once())


@pytest.mark.req("SE-52")
def test_delivery_needs_the_database_and_the_audit_client_folder(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert delivering_outbox({AUDIT_CLIENT_ENV: str(tmp_path)}) is None
    # The platform PKI does not stand in: papaia-audit takes only certificates
    # of its own ingest CA.
    caplog.set_level(logging.WARNING)
    assert delivering_outbox({"ASSIST_DB_DSN": "postgresql://x", "PAPAIA_PKI_DIR": "/pki"}) is None
    assert f"{AUDIT_CLIENT_ENV} is not set" in caplog.text
    outbox = delivering_outbox(_env(tmp_path))
    assert outbox is not None and outbox.delivers


@pytest.mark.req("SE-52")
@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://papaia-audit:8443/v1/ingest", "https"),
        ("https://user@papaia-audit:8443/v1/ingest", "user information"),
        ("https:///v1/ingest", "host"),
        ("https://papaia-audit:8443/v1/ingest?x=1", "query"),
    ],
)
def test_the_ingest_address_is_https_only(tmp_path: Path, url: str, message: str) -> None:
    """Checked at the start, while no certificate is there yet."""
    with pytest.raises(ValueError, match=message):
        delivering_outbox(_env(tmp_path, PAPAIA_AUDIT_INGEST_URL=url))
    assert AuditClientTransport(tmp_path).url == INGEST_URL
    assert INGEST_URL == "https://papaia-audit:8443/v1/ingest"


@pytest.mark.req("SE-52")
def test_without_the_certificate_assist_api_starts_and_the_rows_wait(
    tmp_path: Path, store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    # The start reads the folder and names the missing files at once.
    outbox = delivering_outbox(_env(tmp_path / "audit"))
    assert "ca.crt, client.crt, client.key" in caplog.text
    store.add(_event(), _event())
    for _ in range(2):
        result = _deliver(outbox)
        assert (result.error, result.acknowledged) == ("tls", 0)
    assert sorted(store.bodies) == [1, 2]
    # The kit's line names the missing certificate at every attempt, the module's own once.
    kit = [r.getMessage() for r in caplog.records if r.name == KIT_LOG]
    assert kit == ["audit delivery failed: tls (2 rows, kept, audit_client_missing)"] * 2
    assert caplog.text.count("audit client certificate of papaia-assist missing") == 1
    transport = AuditClientTransport(tmp_path / "audit")
    with pytest.raises(IngestError) as failed:
        asyncio.run(transport.send(b"{}\n"))
    assert (failed.value.reason, failed.value.detail) == ("tls", CLIENT_MISSING)


@pytest.mark.req("SE-52")
def test_unusable_files_hold_the_rows_and_never_show_their_content(
    tmp_path: Path, store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    folder = tmp_path / "audit"
    folder.mkdir()
    for name in AUDIT_CLIENT_FILES:
        (folder / name).write_text("not a certificate", encoding="ascii")
    assert AuditClientTransport(folder).check() == CLIENT_UNUSABLE
    outbox = delivering_outbox(_env(folder))
    store.add(_event())
    assert _deliver(outbox).error == "tls"
    assert sorted(store.bodies) == [1]
    assert CLIENT_UNUSABLE in caplog.text
    assert "not a certificate" not in caplog.text


@pytest.mark.req("SE-52")
def test_a_certificate_that_arrives_after_the_start_delivers_the_waiting_rows(
    tmp_path: Path, store: Store
) -> None:
    """The core issues the certificate later (`papaia-ctl audit cert`) and
    assist-audit-init copies it at the next start of the add-on, while
    assist-api keeps running: the next attempt reads the files."""
    ca = Ca()
    ingest = Ingest(ca, tmp_path / "server")
    folder = tmp_path / "audit"
    outbox = delivering_outbox(_env(folder, PAPAIA_AUDIT_INGEST_URL=ingest.url))
    store.add(_event(), _event("assist-core"))
    with ingest.running():
        assert _deliver(outbox).error == "tls"
        serial = _client_folder(folder, ca)
        assert AuditClientTransport(folder, ingest.url).check() is None
        result = _deliver(outbox)
    assert (result.error, result.sent, result.acknowledged) == (None, 2, 2)
    assert store.bodies == {}
    # The source is the certificate's; every row names it before its component.
    assert ingest.clients == [(AUDIT_SOURCE, serial)]
    assert [row["writer"] for row in ingest.stored] == [
        "papaia-assist/assist-api",
        "papaia-assist/assist-core",
    ]
    assert [row["source_seq"] for row in ingest.stored] == [1, 2]


@pytest.mark.req("SE-52")
def test_a_replaced_certificate_is_presented_without_a_restart(
    tmp_path: Path, store: Store
) -> None:
    """`audit cert` replaces the certificate; the old one stops working at
    papaia-audit, so the next delivery presents the new files."""
    ca = Ca()
    ingest = Ingest(ca, tmp_path / "server")
    folder = tmp_path / "audit"
    first = _client_folder(folder, ca)
    outbox = delivering_outbox(_env(folder, PAPAIA_AUDIT_INGEST_URL=ingest.url))
    store.add(_event())
    with ingest.running():
        assert _deliver(outbox).acknowledged == 1
        second = _client_folder(folder, ca)
        store.add(_event())
        assert _deliver(outbox).acknowledged == 1
    assert first != second
    assert ingest.clients == [(AUDIT_SOURCE, first), (AUDIT_SOURCE, second)]


@pytest.mark.req("SE-52")
def test_the_server_is_checked_against_the_ingest_ca_of_the_folder(
    tmp_path: Path, store: Store
) -> None:
    """A server whose certificate does not chain to `ca.crt` of the folder
    gets no row; the rows wait."""
    ca = Ca()
    ingest = Ingest(ca, tmp_path / "server")
    folder = tmp_path / "audit"
    _client_folder(folder, ca, ca_file=Ca("another CA"))
    transport = AuditClientTransport(folder, ingest.url)
    outbox = delivering_outbox(_env(folder, PAPAIA_AUDIT_INGEST_URL=ingest.url))
    store.add(_event())
    with ingest.running():
        with pytest.raises(IngestError) as refused:
            transport.send_now(b"{}\n")
        result = _deliver(outbox)
    assert refused.value.reason == "tls"
    assert result.error == "tls"
    assert sorted(store.bodies) == [1]
    assert ingest.stored == []


@pytest.mark.req("SE-52")
def test_every_writer_of_the_module_names_the_audit_source() -> None:
    """papaia-audit stores a row only when the part of its writer before the
    first "/" is the source of the client certificate; one row of another
    writer would hold back every later one in the outbox."""
    refused = ml.refused(
        sub="bob", roles=frozenset(), azp="assist-api", correlation_id="c", at=1.8e9, entry="4"
    )
    writers = {
        _event()["writer"],
        _event("assist-core")["writer"],
        refused.event["writer"],
        audit.WRITER,
        audit.GATE_WRITER,
        erasure.API_WRITER,
        main.CORE_WRITER,
        main.MIGRATE_WRITER,
    }
    assert {w.split("/", 1)[0] for w in writers} == {AUDIT_SOURCE}
    assert all(w.count("/") == 1 for w in writers), writers
