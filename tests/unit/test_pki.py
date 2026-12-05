"""Internal TLS from the platform's PKI (contract papaia.platform-pki/1, ADR 0037).

A throwaway CA writes a set in the contract's layout; handshakes run in
memory. Checked against files in the contract's layout, not against the
platform's PKI component.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import os
import socket
import ssl
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.pki import MODULE, SERVICES, PkiError, service_pki, with_database_tls

ROOT = Path(__file__).resolve().parents[2]
NOW = dt.datetime.now(dt.UTC)


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


class Ca:
    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cert = (
            x509.CertificateBuilder()
            .subject_name(_name("test-ca"))
            .issuer_name(_name("test-ca"))
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW - dt.timedelta(minutes=1))
            .not_valid_after(NOW + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self.key.public_key()), critical=False
            )
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(self.key, hashes.SHA256())
        )

    def leaf(self, cn: str, *, server: bool) -> tuple[bytes, bytes, int]:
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
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.DNSName(cn)]), critical=False
            )
        cert = builder.sign(self.key, hashes.SHA256())
        pem = cert.public_bytes(serialization.Encoding.PEM)
        der = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        return pem, der, cert.serial_number

    def write(self, root: Path, service: str, generation: int = 1) -> dict[str, int]:
        d = root / MODULE / service
        d.mkdir(parents=True, exist_ok=True)
        (d / "ca.crt").write_bytes(self.cert.public_bytes(serialization.Encoding.PEM))
        serials = {}
        for kind, server in (("tls", True), ("client", False)):
            cert, key, serial = self.leaf(service, server=server)
            (d / f"{kind}.key").write_bytes(key)
            (d / f"{kind}.crt").write_bytes(cert)
            serials[kind] = serial
        (d / "generation").write_text(f"{generation}\n")
        return serials


def handshake(server: ssl.SSLContext, client: ssl.SSLContext, host: str) -> tuple[int, str]:
    """A TLS handshake in memory: (serial the client saw, version)."""
    c_in, c_out, s_in, s_out = (ssl.MemoryBIO() for _ in range(4))
    cli = client.wrap_bio(c_in, c_out, server_hostname=host)
    srv = server.wrap_bio(s_in, s_out, server_side=True)
    for _ in range(20):
        for side in (cli, srv):
            with contextlib.suppress(ssl.SSLWantReadError):
                side.do_handshake()
        s_in.write(c_out.read())
        c_in.write(s_out.read())
        if cli.version() and srv.version():
            try:
                cli.do_handshake()
                srv.do_handshake()
                break
            except ssl.SSLWantReadError:
                continue
    der = cli.getpeercert(binary_form=True)
    assert der is not None
    return x509.load_der_x509_certificate(der).serial_number, str(cli.version())


@pytest.mark.req("OP-11")
def test_without_the_pki_directory_nothing_changes() -> None:
    assert service_pki({}, "assist-gate") is None
    assert service_pki({"PAPAIA_PKI_DIR": " "}, "assist-gate") is None
    assert with_database_tls({"ASSIST_DB_DSN": "postgresql://a@b/c"}, None) == {}


@pytest.mark.req("OP-11")
def test_a_set_directory_without_the_files_stops_the_start(tmp_path: Path) -> None:
    with pytest.raises(PkiError):
        service_pki({"PAPAIA_PKI_DIR": str(tmp_path)}, "assist-gate")
    d = tmp_path / MODULE / "assist-gate"
    d.mkdir(parents=True)
    (d / "ca.crt").write_text("x")
    (d / "generation").write_text("1")
    (d / "tls.crt").write_text("x")  # key missing
    pki = service_pki({"PAPAIA_PKI_DIR": str(tmp_path)}, "assist-gate")
    assert pki is not None
    with pytest.raises(PkiError):
        pki.server_context()


@pytest.mark.req("OP-11")
def test_services_speak_tls_13_checked_against_the_bundle(tmp_path: Path) -> None:
    ca = Ca()
    serials = ca.write(tmp_path, "assist-gate")
    ca.write(tmp_path, "assist-core")
    env = {"PAPAIA_PKI_DIR": str(tmp_path)}
    gate, core = service_pki(env, "assist-gate"), service_pki(env, "assist-core")
    assert gate is not None and core is not None
    serial, version = handshake(gate.server_context(), core.client_context(), "assist-gate")
    assert serial == serials["tls"] and version == "TLSv1.3"
    # A certificate of another CA is refused.
    other = Ca()
    other.write(tmp_path / "other", "assist-gate")
    foreign = service_pki({"PAPAIA_PKI_DIR": str(tmp_path / "other")}, "assist-gate")
    assert foreign is not None
    with pytest.raises(ssl.SSLCertVerificationError):
        handshake(foreign.server_context(), core.client_context(), "assist-gate")


@pytest.mark.req("OP-11")
def test_a_new_generation_is_loaded_into_the_same_contexts(tmp_path: Path) -> None:
    ca = Ca()
    ca.write(tmp_path, "assist-gate")
    ca.write(tmp_path, "assist-core")
    env = {"PAPAIA_PKI_DIR": str(tmp_path)}
    gate, core = service_pki(env, "assist-gate"), service_pki(env, "assist-core")
    assert gate is not None and core is not None
    now = [1000.0]
    gate.clock = lambda: now[0]
    server, client = gate.server_context(), core.client_context()
    first = handshake(server, client, "assist-gate")[0]
    renewed = ca.write(tmp_path, "assist-gate", generation=2)
    # Within 30 seconds of the last look the handshake keeps the old certificate.
    assert handshake(server, client, "assist-gate")[0] == first
    now[0] += 31
    # The next incoming handshake looks at the generation and uses the new one after it.
    handshake(server, client, "assist-gate")
    assert handshake(server, client, "assist-gate")[0] == renewed["tls"]


@pytest.mark.req("OP-11")
def test_the_database_is_reached_with_verify_full(tmp_path: Path) -> None:
    Ca().write(tmp_path, "assist-core")
    pki = service_pki({"PAPAIA_PKI_DIR": str(tmp_path)}, "assist-core")
    env = {"ASSIST_DB_DSN": "postgresql://assist_core:pw@assist-db/assist"}
    url = with_database_tls(env, pki)["ASSIST_DB_DSN"]
    query = parse_qs(urlsplit(url).query)
    d = tmp_path / MODULE / "assist-core"
    assert query["sslmode"] == ["verify-full"] and query["sslrootcert"] == [str(d / "ca.crt")]
    assert query["sslcert"] == [str(d / "client.crt")]
    assert pki is not None
    with pytest.raises(PkiError):
        pki.database_url("postgresql://a@b/c?sslmode=require")


@pytest.mark.req("OP-01")
def test_the_request_names_every_service_of_the_profile() -> None:
    request = yaml.safe_load((ROOT / "docker" / "assist" / "pki.yaml").read_text())
    names = {s["name"] for s in request["pki"]["services"]}
    assert names == {*SERVICES, "assist-db"}
    for entry in request["pki"]["services"]:
        assert set(entry) <= {"name", "uid", "server", "client"}
        if "server" in entry:
            assert entry["server"]["dns"] == [entry["name"]]


@pytest.mark.req("OP-11")
def test_the_service_listens_with_the_context_the_watcher_reloads(tmp_path: Path) -> None:
    from fastapi import FastAPI  # noqa: PLC0415

    from app.services import main  # noqa: PLC0415

    Ca().write(tmp_path, "assist-gate")
    pki = service_pki({"PAPAIA_PKI_DIR": str(tmp_path)}, "assist-gate")
    assert pki is not None
    config = main.TlsConfig(FastAPI(), pki, host="127.0.0.1", port=0)
    config.load()
    assert config.ssl is config.context
    assert config.context.minimum_version is ssl.TLSVersion.TLSv1_3


@pytest.mark.req("OP-11")
@pytest.mark.parametrize(
    ("with_pki", "profile", "listeners"),
    [
        # The core's proxy and catalog speak plain HTTP to modules under standard,
        # though the core hands over PAPAIA_PKI_DIR in every profile (#9).
        (True, "standard", {8080: False, 8081: True}),
        (True, "kritis", {8080: True, 8081: True}),
        (False, "standard", {8080: False, 8081: False}),
        (False, "kritis", {8080: False, 8081: False}),
    ],
)
def test_assist_api_speaks_tls_to_the_core_only_under_kritis(
    tmp_path: Path, with_pki: bool, profile: str, listeners: dict[int, bool]
) -> None:
    from app.services import main  # noqa: PLC0415

    Ca().write(tmp_path, "assist-api")
    pki = service_pki({"PAPAIA_PKI_DIR": str(tmp_path)}, "assist-api") if with_pki else None
    env = {"PAPAIA_SECURITY_PROFILE": profile}
    assert main.api_listeners(pki, env) == listeners


@pytest.mark.req("OP-11")
def test_an_unknown_profile_stops_assist_api() -> None:
    from app.services import main  # noqa: PLC0415

    with pytest.raises(SystemExit, match="PAPAIA_SECURITY_PROFILE"):
        main.api_listeners(None, {"PAPAIA_SECURITY_PROFILE": "lax"})


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


async def _get(port: int, context: ssl.SSLContext | None) -> tuple[bytes, str | None]:
    """GET /ping on 127.0.0.1:`port`: (status line, TLS version); retried while it starts."""
    for _ in range(100):
        try:
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", port, ssl=context, server_hostname="assist-api" if context else None
            )
        except ConnectionRefusedError:
            await asyncio.sleep(0.05)
            continue
        tls = writer.get_extra_info("ssl_object")
        version = tls.version() if tls is not None else None
        writer.write(b"GET /ping HTTP/1.1\r\nhost: assist-api\r\nconnection: close\r\n\r\n")
        answer = await reader.read()
        writer.close()
        await writer.wait_closed()
        return answer.split(b"\r\n", 1)[0], version
    raise AssertionError(f"nothing listens on {port}")


@pytest.mark.req("OP-11")
def test_assist_api_serves_both_listeners_under_one_lifespan(tmp_path: Path) -> None:
    from collections.abc import AsyncIterator  # noqa: PLC0415
    from contextlib import asynccontextmanager  # noqa: PLC0415

    import uvicorn  # noqa: PLC0415
    from fastapi import FastAPI  # noqa: PLC0415

    from app.services import main  # noqa: PLC0415

    ca = Ca()
    ca.write(tmp_path, "assist-api")
    ca.write(tmp_path, "assist-core")
    env = {"PAPAIA_PKI_DIR": str(tmp_path)}
    pki, caller = service_pki(env, "assist-api"), service_pki(env, "assist-core")
    assert pki is not None and caller is not None
    events: list[str] = []

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        events.append("start")
        yield
        events.append("stop")

    app = FastAPI(lifespan=lifespan)

    @app.get("/ping")
    async def ping() -> dict[str, list[str]]:
        return {"events": events}

    edge, internal = _free_port(), _free_port()
    configs = [
        uvicorn.Config(app, host="127.0.0.1", port=edge, lifespan="off", log_level="warning"),
        main.TlsConfig(
            app, pki, host="127.0.0.1", port=internal, lifespan="off", log_level="warning"
        ),
    ]

    async def run() -> tuple[tuple[bytes, str | None], tuple[bytes, str | None]]:
        stop = asyncio.Event()
        serving = asyncio.create_task(main.serve_together(app, configs, stop))
        try:
            # The proxy's way in speaks plain HTTP, the Assistant's own callers
            # TLS 1.3 checked against the bundle, to the same application.
            return await _get(edge, None), await _get(internal, caller.client_context())
        finally:
            stop.set()
            await serving

    plain, tls = asyncio.run(run())
    assert plain == (b"HTTP/1.1 200 OK", None)
    assert tls == (b"HTTP/1.1 200 OK", "TLSv1.3")
    assert events == ["start", "stop"]


@pytest.mark.req("OP-11", "OP-05")
@pytest.mark.parametrize(
    ("argv", "step"),
    [
        (["assist-erasure-replay", "restore"], "erasure_replay_from_env"),
        (["assist-erasure-replay"], "erasure_replay_from_env"),
        (["assist-post-restore"], "post_restore_from_env"),
    ],
)
def test_the_restore_actions_reach_the_database_with_verify_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], step: str
) -> None:
    # The core runs both actions in the container of assist-migrate (contract
    # generation 14); under kritis the database takes network connections over TLS
    # only, so the actions use the certificate of assist-migrate as the step does.
    from app.services import main  # noqa: PLC0415

    Ca().write(tmp_path, "assist-migrate")
    monkeypatch.setenv("PAPAIA_PKI_DIR", str(tmp_path))
    monkeypatch.setenv("PAPAIA_ERASURE_TRIGGER", "restore")
    monkeypatch.setenv("ASSIST_DB_OWNER_DSN", "postgresql://assist_owner:pw@assist-db/assist")
    seen: list[str] = []

    def run(*_args: object) -> dict[str, int]:
        seen.append(os.environ["ASSIST_DB_OWNER_DSN"])
        return {}

    monkeypatch.setattr(main, step, run)
    monkeypatch.setattr(main, "_INTERNAL_TLS", [])
    monkeypatch.setattr(sys, "argv", ["main", *argv])
    assert main.main() == 0
    (url,) = seen
    query = parse_qs(urlsplit(url).query)
    d = tmp_path / MODULE / "assist-migrate"
    assert query["sslmode"] == ["verify-full"] and query["sslrootcert"] == [str(d / "ca.crt")]
    assert query["sslcert"] == [str(d / "client.crt")]
