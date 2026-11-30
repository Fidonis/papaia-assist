"""Internal TLS from the platform's PKI (contract `papaia.platform-pki/1`, ADR 0037).

The core component `pki` writes, per service of a module,
`<PAPAIA_PKI_DIR>/<module>/<service>/{ca.crt, tls.crt, tls.key, client.crt,
client.key, generation}`. Assist only reads these files: it runs no CA of its
own. `PAPAIA_PKI_DIR` unset or empty means no internal TLS, exactly as
before. Set, every service serves TLS 1.3 with its server certificate,
reaches the other services of Assist with the CA of the bundle and its client
certificate, and connects to its database with `verify-full`. A file that is
missing or unreadable stops the start (fail closed). When `generation`
changes, the certificates are loaded again into the same contexts, so new
connections use them without a restart. The check runs at the start of an
incoming handshake, at most every 30 seconds: no timer of its own (FA-61).
"""

from __future__ import annotations

import contextlib
import ssl
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MODULE = "papaia-assist"
SERVICES = (
    "assist-api",
    "assist-core",
    "assist-gate",
    "assist-reader",
    "assist-timer",
    "assist-migrate",
)
CHECK_S = 30.0
DB_URLS = ("ASSIST_DB_DSN", "ASSIST_DB_OWNER_DSN")


class PkiError(ValueError):
    """The PKI directory is set but does not hold what the contract names."""


@dataclass
class ServicePki:
    """The certificates of one service and the contexts made from them."""

    directory: Path
    _servers: list[ssl.SSLContext] = field(default_factory=list)
    _clients: list[ssl.SSLContext] = field(default_factory=list)
    _generation: str = ""
    clock: Callable[[], float] = time.monotonic
    _checked: float = 0.0

    def __post_init__(self) -> None:
        if not self.ca.is_file() or not (self.directory / "generation").is_file():
            raise PkiError(f"{self.directory}: ca.crt and generation are required")
        self._generation = self.generation()

    @property
    def ca(self) -> Path:
        return self.directory / "ca.crt"

    def _pair(self, kind: str) -> tuple[Path, Path] | None:
        cert, key = self.directory / f"{kind}.crt", self.directory / f"{kind}.key"
        if not cert.exists() and not key.exists():
            return None
        if not cert.is_file() or not key.is_file():
            raise PkiError(f"{self.directory}: {kind}.crt and {kind}.key belong together")
        return cert, key

    @property
    def server_pair(self) -> tuple[Path, Path] | None:
        return self._pair("tls")

    @property
    def client_pair(self) -> tuple[Path, Path] | None:
        return self._pair("client")

    def generation(self) -> str:
        try:
            return (self.directory / "generation").read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError) as exc:
            raise PkiError(f"{self.directory}: generation cannot be read") from exc

    def server_context(self) -> ssl.SSLContext:
        """TLS 1.3 with the server certificate; a client certificate is asked for, not required.

        Callers are still identified by their signed requests; the reverse
        proxy reaches assist-api without a client certificate.
        """
        pair = self.server_pair
        if pair is None:
            raise PkiError(f"{self.directory}: this service has no server certificate")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        self._load(ctx, pair)
        ctx.verify_mode = ssl.CERT_OPTIONAL
        ctx.sni_callback = self._on_hello
        self._servers.append(ctx)
        return ctx

    def _on_hello(self, _sock: object, _name: str | None, _ctx: ssl.SSLContext) -> None:
        """Every incoming handshake: look at `generation` (at most every 30 s)."""
        self.refresh()

    def refresh(self) -> bool:
        """`reload` at most every `CHECK_S`; a broken set keeps the old certificates."""
        now = self.clock()
        if now - self._checked < CHECK_S:
            return False
        self._checked = now
        # A half-written set is read again at the next check.
        with contextlib.suppress(PkiError, OSError, ssl.SSLError):
            return self.reload()
        return False

    def client_context(self) -> ssl.SSLContext:
        """TLS 1.3 towards other services of the module, checked against the bundle."""
        ctx = ssl.create_default_context(cafile=str(self.ca))
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        pair = self.client_pair
        if pair is not None:
            ctx.load_cert_chain(str(pair[0]), str(pair[1]))
        self._clients.append(ctx)
        return ctx

    def _load(self, ctx: ssl.SSLContext, pair: tuple[Path, Path]) -> None:
        try:
            ctx.load_cert_chain(str(pair[0]), str(pair[1]))
            ctx.load_verify_locations(cafile=str(self.ca))
        except (OSError, ssl.SSLError) as exc:
            raise PkiError(f"{self.directory}: {exc}") from exc

    def reload(self) -> bool:
        """Load the files again when `generation` changed; True when it did."""
        current = self.generation()
        if current == self._generation:
            return False
        server, client = self.server_pair, self.client_pair
        for ctx in self._servers:
            if server is not None:
                self._load(ctx, server)
        for ctx in self._clients:
            ctx.load_verify_locations(cafile=str(self.ca))
            if client is not None:
                ctx.load_cert_chain(str(client[0]), str(client[1]))
        self._generation = current
        return True

    def database_url(self, dsn: str) -> str:
        """The database URL with `verify-full` against the bundle (and the client pair)."""
        parts = urlsplit(dsn)
        query = dict(parse_qsl(parts.query))
        mode = query.get("sslmode")
        if mode is not None and mode != "verify-full":
            raise PkiError(f"with the PKI the database needs sslmode=verify-full, not {mode}")
        query["sslmode"] = "verify-full"
        query.setdefault("sslrootcert", str(self.ca))
        pair = self.client_pair
        if pair is not None:
            query.setdefault("sslcert", str(pair[0]))
            query.setdefault("sslkey", str(pair[1]))
        return urlunsplit(parts._replace(query=urlencode(query)))


def service_pki(env: Mapping[str, str], service: str) -> ServicePki | None:
    """The PKI of `service`, or None without `PAPAIA_PKI_DIR` (behaviour as before)."""
    root = env.get("PAPAIA_PKI_DIR", "").strip()
    if not root:
        return None
    if service not in SERVICES:
        raise PkiError(f"unknown service {service}")
    return ServicePki(Path(root) / MODULE / service)


def with_database_tls(env: Mapping[str, str], pki: ServicePki | None) -> dict[str, str]:
    """The database URLs of `env` with TLS when the PKI is set; unchanged otherwise."""
    if pki is None:
        return {}
    return {name: pki.database_url(env[name]) for name in DB_URLS if env.get(name)}
