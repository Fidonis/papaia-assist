"""Client keys of assist-api and assist-gate (ASS-39-A1; papaia architecture "Client keys").

Both clients authenticate at the token endpoint with `private_key_jwt`. The private key
is made once in the client's own volume and never leaves it; only the public JWK set is
handed to the core, whose realm sync registers it. These checks need no identity
provider: the assertions are verified here with the public key alone.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from papaia_kit.exchange import PrivateKeyJwt

from app.auth.client_key import (
    PUBLIC_MEMBERS,
    ClientKeyError,
    KeyFileSigner,
    assertion,
    client_auth_from_env,
    create_client_key,
    publish_jwks,
)

TOKEN_URL = "https://kc.test/realms/papaia/protocol/openid-connect/token"


def _write_key(path: Path, key: object, mode: int = 0o600) -> Path:
    assert isinstance(key, ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    path.write_bytes(pem)
    path.chmod(mode)
    return path


@pytest.fixture
def ec_key_file(tmp_path: Path) -> Path:
    return _write_key(tmp_path / "client.pem", ec.generate_private_key(ec.SECP256R1()))


@pytest.mark.req("OP-01", "AR-08")
def test_an_assertion_is_signed_with_the_clients_key_and_verifies_with_its_public_key(
    ec_key_file: Path,
) -> None:
    signer = KeyFileSigner.from_file(ec_key_file)
    form = assertion(PrivateKeyJwt(signer), "assist-gate", TOKEN_URL, now=1_700_000_000)
    assert form["client_id"] == "assist-gate"
    assert form["client_assertion_type"] == (
        "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    )
    assert "client_secret" not in form
    (public,) = signer.jwks()["keys"]
    key = jwt.PyJWK(public).key
    claims = jwt.decode(
        form["client_assertion"],
        key,
        algorithms=["ES256"],
        audience=TOKEN_URL,
        options={"verify_exp": False, "verify_iat": False},
    )
    assert claims["iss"] == claims["sub"] == "assist-gate"
    assert claims["exp"] - claims["iat"] <= 60  # noqa: PLR2004
    assert jwt.get_unverified_header(form["client_assertion"])["kid"] == signer.kid


@pytest.mark.req("OP-01", "AR-08")
def test_every_assertion_has_its_own_id(ec_key_file: Path) -> None:
    auth = PrivateKeyJwt(KeyFileSigner.from_file(ec_key_file))
    first = assertion(auth, "assist-api", TOKEN_URL, now=1_700_000_000)
    second = assertion(auth, "assist-api", TOKEN_URL, now=1_700_000_000)
    ids = {
        jwt.decode(f["client_assertion"], options={"verify_signature": False})["jti"]
        for f in (first, second)
    }
    assert len(ids) == 2  # noqa: PLR2004


@pytest.mark.req("OP-01", "AR-08")
def test_the_public_set_holds_public_members_only_and_a_thumbprint_kid(ec_key_file: Path) -> None:
    signer = KeyFileSigner.from_file(ec_key_file)
    (public,) = signer.jwks()["keys"]
    assert set(public) <= PUBLIC_MEMBERS
    assert public["use"] == "sig" and public["alg"] == "ES256" and public["crv"] == "P-256"
    assert "d" not in public
    # RFC 7638: the same key gives the same kid, wherever it is computed.
    assert KeyFileSigner.from_file(ec_key_file).kid == signer.kid == public["kid"]


@pytest.mark.req("OP-01", "AR-08")
def test_an_rsa_key_of_3072_bits_signs_with_rs256(tmp_path: Path) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    signer = KeyFileSigner.from_file(_write_key(tmp_path / "k.pem", key))
    assert signer.alg == "RS256"
    form = assertion(PrivateKeyJwt(signer), "assist-gate", TOKEN_URL, now=1_700_000_000)
    (public,) = signer.jwks()["keys"]
    jwt.decode(
        form["client_assertion"],
        jwt.PyJWK(public).key,
        algorithms=["RS256"],
        audience=TOKEN_URL,
        options={"verify_exp": False, "verify_iat": False},
    )


@pytest.mark.req("OP-01", "AR-08")
@pytest.mark.parametrize(
    "key",
    [
        pytest.param(lambda: rsa.generate_private_key(65537, 2048), id="rsa-2048"),
        pytest.param(lambda: ec.generate_private_key(ec.SECP384R1()), id="ec-p384"),
    ],
)
def test_a_key_the_core_would_refuse_stops_the_start(tmp_path: Path, key: object) -> None:
    assert callable(key)
    with pytest.raises(ClientKeyError):
        KeyFileSigner.from_file(_write_key(tmp_path / "k.pem", key()))


@pytest.mark.req("OP-01", "AR-08")
def test_a_key_file_others_may_read_or_a_link_stops_the_start(
    tmp_path: Path, ec_key_file: Path
) -> None:
    ec_key_file.chmod(0o640)
    with pytest.raises(ClientKeyError, match="group or others"):
        KeyFileSigner.from_file(ec_key_file)
    ec_key_file.chmod(0o600)
    link = tmp_path / "link.pem"
    link.symlink_to(ec_key_file)
    with pytest.raises(ClientKeyError):
        KeyFileSigner.from_file(link)
    with pytest.raises(ClientKeyError):
        KeyFileSigner.from_file(tmp_path / "missing.pem")
    (tmp_path / "junk.pem").write_bytes(b"not a key")
    (tmp_path / "junk.pem").chmod(0o600)
    with pytest.raises(ClientKeyError):
        KeyFileSigner.from_file(tmp_path / "junk.pem")


@pytest.mark.req("OP-01", "AR-08")
def test_the_key_step_makes_the_key_once_and_writes_the_public_set(tmp_path: Path) -> None:
    folder = tmp_path / "gate"
    folder.mkdir()
    assert create_client_key(folder) is True
    key, public = folder / "client.pem", folder / "client.jwks.json"
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert stat.S_IMODE(public.stat().st_mode) == 0o644
    doc = json.loads(public.read_text())
    assert all(set(k) <= PUBLIC_MEMBERS for k in doc["keys"])
    assert "PRIVATE" not in public.read_text()
    assert doc == KeyFileSigner.from_file(key).jwks()
    before = key.read_bytes()
    # A second start keeps the key: the registered public key stays valid.
    assert create_client_key(folder) is False
    assert key.read_bytes() == before
    assert json.loads(public.read_text()) == doc


@pytest.mark.req("OP-01", "AR-08")
def test_the_key_step_refuses_a_key_others_may_read(tmp_path: Path) -> None:
    folder = tmp_path / "api"
    folder.mkdir()
    _write_key(folder / "client.pem", ec.generate_private_key(ec.SECP256R1()), mode=0o644)
    with pytest.raises(ClientKeyError):
        create_client_key(folder)


@pytest.mark.req("OP-01", "AR-08")
def test_publishing_copies_only_a_public_set_into_the_core_folder(tmp_path: Path) -> None:
    source = tmp_path / "gate"
    source.mkdir()
    create_client_key(source)
    out = tmp_path / "keys"
    out.mkdir(mode=0o755)
    assert publish_jwks(source / "client.jwks.json", out, "assist-gate") is True
    target = out / "assist-gate.jwks.json"
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert target.read_bytes() == (source / "client.jwks.json").read_bytes()
    # Unchanged: nothing is written again.
    assert publish_jwks(source / "client.jwks.json", out, "assist-gate") is False
    assert [p.name for p in out.iterdir()] == ["assist-gate.jwks.json"]


@pytest.mark.req("OP-01", "AR-08")
def test_publishing_refuses_a_private_member_and_a_link(tmp_path: Path, ec_key_file: Path) -> None:
    signer = KeyFileSigner.from_file(ec_key_file)
    (public,) = signer.jwks()["keys"]
    private = tmp_path / "private.jwks.json"
    private.write_text(json.dumps({"keys": [{**public, "d": "AAAA"}]}))
    out = tmp_path / "keys"
    out.mkdir()
    with pytest.raises(ClientKeyError, match="private"):
        publish_jwks(private, out, "assist-gate")
    unknown = tmp_path / "unknown.jwks.json"
    unknown.write_text(json.dumps({"keys": [{**public, "x5c": ["AAAA"]}]}))
    with pytest.raises(ClientKeyError):
        publish_jwks(unknown, out, "assist-gate")
    good = tmp_path / "good.jwks.json"
    good.write_text(json.dumps(signer.jwks()))
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text("{}")
    (out / "assist-gate.jwks.json").symlink_to(elsewhere)
    with pytest.raises(ClientKeyError):
        publish_jwks(good, out, "assist-gate")
    assert elsewhere.read_text() == "{}"
    with pytest.raises(ClientKeyError):
        publish_jwks(good, out, "../assist-gate")
    assert sorted(os.listdir(out)) == ["assist-gate.jwks.json"]


@pytest.mark.req("OP-01", "AR-08")
def test_a_client_takes_its_key_file_and_never_a_secret(ec_key_file: Path) -> None:
    auth = client_auth_from_env(
        {"ASSIST_GATE_CLIENT_KEY_FILE": str(ec_key_file)}, "ASSIST_GATE_CLIENT_KEY_FILE"
    )
    assert isinstance(auth, PrivateKeyJwt)
    with pytest.raises(SystemExit, match="ASSIST_GATE_CLIENT_KEY_FILE"):
        client_auth_from_env({}, "ASSIST_GATE_CLIENT_KEY_FILE")
    with pytest.raises(SystemExit, match="private_key_jwt"):
        client_auth_from_env(
            {"ASSIST_WEB_CLIENT_KEY_FILE": str(ec_key_file), "ASSIST_WEB_CLIENT_SECRET": "x"},
            "ASSIST_WEB_CLIENT_KEY_FILE",
        )
    with pytest.raises(SystemExit, match="ASSIST_WEB_CLIENT_KEY_FILE"):
        client_auth_from_env(
            {"ASSIST_WEB_CLIENT_KEY_FILE": "/nonexistent/client.pem"}, "ASSIST_WEB_CLIENT_KEY_FILE"
        )


@pytest.mark.req("SE-04")
def test_each_key_step_makes_only_the_keys_its_environment_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # assist-api runs as the account that owns the core's configuration (ADR 0048):
    # its key is made by `assist-api-key` as that account, the gate's keys by
    # `assist-keys` as uid 10001.
    from app.services import main  # noqa: PLC0415

    for name in ("ASSIST_WEB_CLIENT_KEY_DIR", "ASSIST_GATE_CLIENT_KEY_DIR", "ASSIST_GRANT_KEY_DIR"):
        monkeypatch.delenv(name, raising=False)
    api, gate, keys = (tmp_path / n for n in ("api", "gate", "keys"))
    for folder in (api, gate, keys):
        folder.mkdir(mode=0o700)
    monkeypatch.setenv("ASSIST_GRANT_KEY_DIR", str(keys))
    monkeypatch.setenv("ASSIST_GATE_CLIENT_KEY_DIR", str(gate))
    assert main.client_keys_from_env() == {"master key": "created", "assist-gate": "created"}
    assert sorted(p.name for p in api.iterdir()) == []
    monkeypatch.delenv("ASSIST_GATE_CLIENT_KEY_DIR")
    monkeypatch.delenv("ASSIST_GRANT_KEY_DIR")
    with pytest.raises(SystemExit, match="ASSIST_WEB_CLIENT_KEY_DIR"):
        main.api_key_from_env()
    with pytest.raises(SystemExit):
        main.client_keys_from_env()
    monkeypatch.setenv("ASSIST_WEB_CLIENT_KEY_DIR", str(api))
    assert main.api_key_from_env() == {"assist-api": "created"}
    assert main.api_key_from_env() == {"assist-api": "kept"}
    assert sorted(p.name for p in api.iterdir()) == ["client.jwks.json", "client.pem"]
