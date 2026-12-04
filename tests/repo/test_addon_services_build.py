"""Every service of the add-on starts from the package's own environment (ASS-01, ASS-39).

The services are built with exactly the variables the add-on compose file gives
them, with stand-in values for what the core and the operator's `.env` fill
in. assist-core must come up with its conversation worker: without it the
core only stores events and nobody gets an answer (ASS-01-A1).
"""

from __future__ import annotations

import base64
import datetime as dt
import os
import re
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI

from app.auth.client_key import create_client_key
from app.db import audit_outbox
from app.ops.erasure import MODULE
from app.ops.erasure_link import ApiErasure
from app.services import main

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "deploy" / "papaia-addon" / "docker-compose.yml"
# The long-running services; the one-shot steps migrate and make keys only.
BUILT = ("assist-api", "assist-core", "assist-gate")
_VAR = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?::?([-?+])([^}]*))?\}")


def _compose() -> dict[str, Any]:
    data = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _stand_in(name: str) -> str:
    """A value of the right form for a variable the core or the operator sets."""
    if name.startswith("OIDC_") or name.endswith("_HOST"):
        return "https://id.example.test/realms/papaia"
    if name == "PAPAIA_ASSIST_INLET_SECRET":
        return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
    return secrets.token_hex(24)


def _resolve(value: object) -> str:
    def one(m: re.Match[str]) -> str:
        name, op, arg = m.groups()
        if op == "-":
            return arg
        if op == "+":
            return ""  # no PKI in this check: plain internal addresses
        return _stand_in(name)

    return _VAR.sub(one, str(value))


def _local_ca(folder: Path) -> Path:
    """A throwaway CA in place of the core's local-ca.crt (manifest `local_ca_env`)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "stand-in local CA")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = folder / "certs" / "local-ca.crt"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return path


def _environment(service: str, keys: Path) -> dict[str, str]:
    env = {
        k: _resolve(v) for k, v in _compose()["services"][service].get("environment", {}).items()
    }
    if "ASSIST_GRANT_KEY_DIR" in env:
        env["ASSIST_GRANT_KEY_DIR"] = str(keys)
    if "SSL_CERT_FILE" in env:
        # The bundled identity provider's CA from the core's certificate folder; the
        # clients load it when they are made, so the file must exist.
        env["SSL_CERT_FILE"] = str(_local_ca(keys))
    for name in [n for n in env if n.endswith("_CLIENT_KEY_FILE")]:
        # The client's own key, as the add-on's key step makes it (ASS-39-A1).
        folder = keys / "client-key"
        folder.mkdir(mode=0o700, exist_ok=True)
        create_client_key(folder)
        env[name] = str(folder / "client.pem")
    if "ASSIST_ERASURE_KEY_FILE" in env:
        # The erasure journal as the core hands it to a writer (ADR 0048): the
        # installation key as hex text, the module's journal file in an empty
        # folder, and the local copy.
        journal = keys / "erasure"
        for place in ("target", "local"):
            (journal / place).mkdir(mode=0o700, parents=True, exist_ok=True)
        (journal / "target" / f"{MODULE}.jsonl").touch(mode=0o600)
        key = journal / "erasure-hmac"
        key.write_text(secrets.token_hex(32) + "\n", encoding="ascii")
        key.chmod(0o400)
        env["ASSIST_ERASURE_TARGET_DIR"] = str(journal / "target")
        env["ASSIST_ERASURE_LOCAL_DIR"] = str(journal / "local")
        env["ASSIST_ERASURE_KEY_FILE"] = str(key)
    return env


def _build(service: str, keys: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    for name in list(os.environ):
        if name.startswith(("ASSIST_", "PAPAIA_")):
            monkeypatch.delenv(name)
    for name, value in _environment(service, keys).items():
        monkeypatch.setenv(name, value)
    return main.build(service)


@pytest.fixture
def keys(tmp_path: Path) -> Path:
    key = tmp_path / "master.key"
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o600)
    return tmp_path


@pytest.mark.parametrize("service", BUILT)
@pytest.mark.req("OP-01")
def test_every_service_builds_from_the_addon_environment(
    service: str, keys: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert isinstance(_build(service, keys, monkeypatch), FastAPI)


@pytest.mark.req("AR-02", "OP-01")
def test_the_core_of_the_addon_has_its_conversation_worker(
    keys: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _build("assist-core", keys, monkeypatch)
    assert getattr(app.state, "worker", None) is not None


@pytest.mark.req("AR-02", "OP-01")
def test_the_core_answers_to_the_channel_of_assist_api_as_its_assistant() -> None:
    services = _compose()["services"]
    core, api = services["assist-core"]["environment"], services["assist-api"]["environment"]
    # The answers go to the window's channel endpoint, signed with the inlet secret.
    assert core["ASSIST_CHANNEL_URL"] == "http${PAPAIA_PKI_DIR:+s}://assist-api:8081/channel"
    assert core["ASSIST_INLET_SECRET"] == api["ASSIST_INLET_SECRET"]
    # The window and the core name the assistant alike: its account in every room.
    assert core["ASSIST_ASSISTANT_ID"] == api["ASSIST_ASSISTANT_ID"]
    assert core["ASSIST_CHANNEL"] == "web"
    assert "assist-front" in services["assist-core"]["networks"]
    assert "assist-front" in services["assist-api"]["networks"]


@pytest.mark.req("OP-11", "OP-01")
def test_the_assistants_own_services_reach_assist_api_on_its_internal_port() -> None:
    # 8080 of assist-api is the core's way in and speaks TLS only under kritis;
    # the Assistant's own callers keep TLS whenever the platform PKI is there (#9).
    urls = {
        f"{name}.{key}": value
        for name, service in _compose()["services"].items()
        for key, value in dict(service.get("environment") or {}).items()
        if isinstance(value, str) and "//assist-api:" in value
    }
    assert set(urls) == {
        "assist-core.ASSIST_CHANNEL_URL",
        "assist-core.ASSIST_ERASURE_WRITER_URL",
        "assist-timer.ASSIST_DUE_URL",
    }
    internal = "http${PAPAIA_PKI_DIR:+s}://assist-api:8081"
    assert all(url == internal or url.startswith(f"{internal}/") for url in urls.values()), urls


@pytest.mark.req("SE-21", "OP-01")
def test_the_core_reaches_the_gate_with_its_own_secret() -> None:
    # Tools and workflows of a turn go through assist-gate for the event's person
    # (ASS-28, ASS-31): the core gets the gate's address and its own caller
    # secret, the same the gate checks for `assist-core`.
    services = _compose()["services"]
    core, api, gate = (
        services[s]["environment"] for s in ("assist-core", "assist-api", "assist-gate")
    )
    assert core["ASSIST_GATE_URL"] == api["ASSIST_GATE_URL"]
    assert core["ASSIST_GATE_CORE_SECRET"] == gate["ASSIST_GATE_CORE_SECRET"]
    # The core secret is given to the core and the gate only; the core holds no
    # other caller's secret. It reads the platform catalog only to learn whether
    # Flow is installed (ADR 0065); its tools still come from the gate alone.
    holders = {
        s for s, d in services.items() if "ASSIST_GATE_CORE_SECRET" in d.get("environment", {})
    }
    assert holders == {"assist-core", "assist-gate"}
    assert "ASSIST_GATE_API_SECRET" not in core
    assert core["ASSIST_PLATFORM_CATALOG"] == gate["ASSIST_PLATFORM_CATALOG"]
    assert "assist-int" in services["assist-core"]["networks"]


@pytest.mark.req("SE-21", "OP-01")
def test_the_core_of_the_addon_builds_the_gate_for_each_person(
    keys: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build("assist-core", keys, monkeypatch)
    gate = main.person_gate(os.environ)
    assert gate is not None
    _, anna = gate.for_person("anna", "fido")
    _, ben = gate.for_person("ben", "fido")
    assert (anna.person, ben.person) == ("anna", "ben")


@pytest.mark.req("FA-52", "OP-05")
def test_deletions_of_assist_api_go_to_the_erasure_journal(
    keys: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ADR 0048: with the package's settings assist-api writes each deletion to the
    # journal first; without them it would delete without a line.
    made: list[object] = []
    original = main.eraser_from_env  # type: ignore[attr-defined]

    def spy(env: Any, **kwargs: Any) -> object:
        eraser = original(env, **kwargs)
        made.append(eraser)
        return eraser

    monkeypatch.setattr(main, "eraser_from_env", spy)
    _build("assist-api", keys, monkeypatch)
    assert made and all(e is not None for e in made)


@pytest.mark.req("OP-01", "SE-52")
def test_assist_api_delivers_audit_rows_with_the_cores_audit_certificate(
    keys: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # papaia-audit takes only the certificate the core issues for papaia-assist
    # (ADR 0051): with the package's settings assist-api delivers with the copy of
    # that folder, also without the platform PKI, and starts while it is missing.
    made: list[audit_outbox.Outbox | None] = []
    original = audit_outbox.delivering_outbox

    def spy(env: Mapping[str, str]) -> audit_outbox.Outbox | None:
        outbox = original(env)
        made.append(outbox)
        return outbox

    monkeypatch.setattr(audit_outbox, "delivering_outbox", spy)
    assert isinstance(_build("assist-api", keys, monkeypatch), FastAPI)
    assert os.environ[audit_outbox.AUDIT_CLIENT_ENV] == "/run/papaia-assist/audit/client"
    assert os.environ["PAPAIA_PKI_DIR"] == ""
    assert len(made) == 1
    assert made[0] is not None and made[0].delivers


@pytest.mark.req("FA-52", "OP-05")
def test_deletions_of_assist_core_ask_assist_api_for_their_line(
    keys: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The core binds the journal into the writers only; the core of Assist asks
    # assist-api for each line and holds no journal of its own (ADR 0048).
    made: list[object] = []
    original = main.erasure_lines_from_env

    def spy(env: Any) -> object:
        lines = original(env)
        made.append(lines)
        return lines

    def no_journal(*_args: Any, **_kwargs: Any) -> object:
        pytest.fail("assist-core opens no journal of its own")

    monkeypatch.setattr(main, "erasure_lines_from_env", spy)
    monkeypatch.setattr(main, "eraser_from_env", no_journal)
    _build("assist-core", keys, monkeypatch)
    assert made and all(isinstance(m, ApiErasure) for m in made)
