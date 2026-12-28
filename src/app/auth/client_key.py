"""Client keys of assist-api and assist-gate: `private_key_jwt` at the token endpoint (ASS-39).

Both confidential clients authenticate with a signed assertion (RFC 7523 section 2.2),
never with a client secret. The key pair is made once by the one-shot key step, in a
volume of the client's own; the private key never leaves it (mode 0600, uid 10001) and
each client mounts only its own volume, read-only. The public JWK set goes to the core:
the publish step copies it to `$PAPAIA_CONFIG_DIR/addons/papaia-assist/keys/`, which
the manifest declares under `client_keys`, and the core's realm sync registers it at
the client. Nobody copies a value from the identity provider's console.

The key profile is the one the core accepts: EC P-256 (ES256) or RSA of 3072 to 8192
bits (RS256), `use: sig`, `kid` the RFC 7638 thumbprint, public members only.
The kit builds the assertion (`papaia_kit.exchange.PrivateKeyJwt`); this module holds
the key and signs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from papaia_kit.exchange import PrivateKeyJwt

KEY_FILE = "client.pem"
JWKS_FILE = "client.jwks.json"
MAX_FILE_BYTES = 16 * 1024
RSA_MIN_BITS = 3072
RSA_MAX_BITS = 8192
EC_COORDINATE_BYTES = 32
# What the core accepts in a client's key file; anything else is refused there.
PUBLIC_MEMBERS = frozenset({"kty", "kid", "use", "alg", "crv", "x", "y", "n", "e"})
PRIVATE_MEMBERS = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})
MAX_KEYS = 2
# The clients whose public sets the publish step hands to the core, by file name.
CLIENT = re.compile(r"^[a-z][a-z0-9-]{0,62}$")


class ClientKeyError(ValueError):
    """A client key or key set that cannot be used; the message names the reason."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_bytes(value: int, length: int | None = None) -> bytes:
    return value.to_bytes(length or max(1, (value.bit_length() + 7) // 8), "big")


def _read_private(path: Path) -> bytes:
    """The bytes of a key file that is a regular file, no link, readable by its owner only."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ClientKeyError(f"{path} cannot be opened: {exc.strerror}") from None
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ClientKeyError(f"{path} is not a regular file")
        if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise ClientKeyError(f"{path} is readable by group or others (chmod 0600)")
        if st.st_size > MAX_FILE_BYTES:
            raise ClientKeyError(f"{path} is larger than {MAX_FILE_BYTES} bytes")
        return fh.read(MAX_FILE_BYTES + 1)


class KeyFileSigner:
    """The client's private key as the kit's `Signer`: alg, kid and sign(bytes)."""

    def __init__(self, key: object) -> None:
        if isinstance(key, ec.EllipticCurvePrivateKey):
            if not isinstance(key.curve, ec.SECP256R1):
                raise ClientKeyError("an EC client key must be on P-256")
            numbers = key.public_key().public_numbers()
            public: dict[str, str] = {
                "crv": "P-256",
                "kty": "EC",
                "x": _b64(_int_bytes(numbers.x, EC_COORDINATE_BYTES)),
                "y": _b64(_int_bytes(numbers.y, EC_COORDINATE_BYTES)),
            }
            self._alg = "ES256"
        elif isinstance(key, rsa.RSAPrivateKey):
            if not RSA_MIN_BITS <= key.key_size <= RSA_MAX_BITS:
                raise ClientKeyError(
                    f"an RSA client key needs {RSA_MIN_BITS} to {RSA_MAX_BITS} bits"
                )
            rsa_numbers = key.public_key().public_numbers()
            public = {
                "e": _b64(_int_bytes(rsa_numbers.e)),
                "kty": "RSA",
                "n": _b64(_int_bytes(rsa_numbers.n)),
            }
            self._alg = "RS256"
        else:
            raise ClientKeyError("a client key must be EC P-256 or RSA")
        self._key = key
        # RFC 7638: SHA-256 over the required members in lexical order, no white space.
        canonical = json.dumps(public, sort_keys=True, separators=(",", ":")).encode()
        self._kid = _b64(hashlib.sha256(canonical).digest())
        self._public = public

    def __repr__(self) -> str:
        return f"KeyFileSigner(alg={self._alg!r}, kid={self._kid!r})"

    @classmethod
    def from_file(cls, path: str | os.PathLike[str]) -> KeyFileSigner:
        data = _read_private(Path(path))
        try:
            key = serialization.load_pem_private_key(data, password=None)
        except (ValueError, TypeError):
            raise ClientKeyError(f"{path} holds no unencrypted PEM private key") from None
        return cls(key)

    @property
    def alg(self) -> str:
        return self._alg

    @property
    def kid(self) -> str:
        return self._kid

    def sign(self, signing_input: bytes) -> bytes:
        if isinstance(self._key, ec.EllipticCurvePrivateKey):
            # JWS wants r and s as two fixed-length integers, not DER (RFC 7518 3.4).
            r, s = decode_dss_signature(self._key.sign(signing_input, ec.ECDSA(hashes.SHA256())))
            return _int_bytes(r, EC_COORDINATE_BYTES) + _int_bytes(s, EC_COORDINATE_BYTES)
        assert isinstance(self._key, rsa.RSAPrivateKey)  # noqa: S101 - set in __init__
        return self._key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())

    def jwks(self) -> dict[str, list[dict[str, str]]]:
        """The public JWK set the core registers at the client."""
        return {"keys": [{**self._public, "kid": self._kid, "use": "sig", "alg": self._alg}]}


def client_auth(path: str | os.PathLike[str]) -> PrivateKeyJwt:
    return PrivateKeyJwt(KeyFileSigner.from_file(path))


def assertion(auth: PrivateKeyJwt, client_id: str, audience: str, now: float) -> dict[str, str]:
    """The form fields of one request: `client_id` and a fresh signed assertion.

    `audience` is the realm's issuer: Keycloak checks it against its own public
    addresses, also when the request goes to an endpoint on the internal network.
    Every request gets a new assertion with its own `jti`, valid 60 seconds.
    """
    form: dict[str, str] = {}
    auth.apply(client_id, audience, now, form, {})
    return form


def refuse_client_secret(env: Mapping[str, str], key_var: str) -> None:
    """Stop the start on a client secret left over from an earlier release.

    `ASSIST_<X>_CLIENT_SECRET` beside `key_var` (`ASSIST_<X>_CLIENT_KEY_FILE`): no
    installation runs on with a secret it no longer uses.
    """
    if not key_var.endswith("_CLIENT_KEY_FILE"):
        raise ValueError(f"{key_var} names no client key file")
    secret_var = key_var.removesuffix("_KEY_FILE") + "_SECRET"
    if env.get(secret_var):
        raise SystemExit(
            f"{secret_var}: the client authenticates with private_key_jwt only; "
            f"remove the secret and set {key_var}"
        )


def client_auth_from_env(env: Mapping[str, str], key_var: str) -> PrivateKeyJwt:
    """The client's key file named by `key_var` (`ASSIST_<X>_CLIENT_KEY_FILE`)."""
    refuse_client_secret(env, key_var)
    path = env.get(key_var, "")
    if not path:
        raise SystemExit(f"{key_var} must be set")
    try:
        return client_auth(path)
    except ClientKeyError as exc:
        raise SystemExit(f"{key_var}: {exc}") from None


def _write_new(path: Path, data: bytes, mode: int) -> None:
    """Write `path` through a temporary file in its folder and a rename; never via a link."""
    folder = path.parent
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ClientKeyError(f"{path} is a link or no regular file")
    tmp = folder / f".{path.name}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)  # the umask must not narrow what the core reads
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _jwks_bytes(doc: Mapping[str, Any]) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode()


def create_client_key(folder: str | os.PathLike[str]) -> bool:
    """Make the client's EC P-256 key once and write its public set; True if it was made.

    An existing key is kept and must pass the checks of the client's start, so the
    registered public key stays valid across restarts and upgrades.
    """
    folder = Path(folder)
    key_path = folder / KEY_FILE
    made = False
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        signer = KeyFileSigner.from_file(key_path)
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        with os.fdopen(fd, "wb") as fh:
            fh.write(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
        signer, made = KeyFileSigner(key), True
    data = _jwks_bytes(signer.jwks())
    public = folder / JWKS_FILE
    if made or not public.is_file() or public.is_symlink() or public.read_bytes() != data:
        _write_new(public, data, 0o644)
    return made


def check_public_jwks(doc: object) -> dict[str, list[dict[str, str]]]:
    """A JWK set with public signing keys only, as the core accepts it; else ClientKeyError."""
    if not isinstance(doc, dict) or set(doc) != {"keys"} or not isinstance(doc["keys"], list):
        raise ClientKeyError("not a JWK set (an object with keys only)")
    keys = doc["keys"]
    if not 0 < len(keys) <= MAX_KEYS:
        raise ClientKeyError(f"a client key set holds 1 to {MAX_KEYS} keys")
    for key in keys:
        if not isinstance(key, dict):
            raise ClientKeyError("a key must be an object")
        private = sorted(PRIVATE_MEMBERS & set(key))
        if private:
            raise ClientKeyError(f"private key member {', '.join(private)}; public keys only")
        unknown = sorted(set(key) - PUBLIC_MEMBERS)
        if unknown:
            raise ClientKeyError(f"unknown member {', '.join(unknown)}")
        if not all(isinstance(v, str) for v in key.values()):
            raise ClientKeyError("every member of a key must be a string")
        if key.get("use") != "sig" or key.get("kty") not in ("EC", "RSA") or not key.get("kid"):
            raise ClientKeyError("a key needs kty EC or RSA, use sig and a kid")
    return {"keys": [dict(k) for k in keys]}


def publish_jwks(source: str | os.PathLike[str], out: str | os.PathLike[str], client: str) -> bool:
    """Copy the checked public set of `client` to `<out>/<client>.jwks.json`; True if written."""
    if not CLIENT.match(client):
        raise ClientKeyError(f"{client!r} is no client name")
    source, out = Path(source), Path(out)
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ClientKeyError(f"{source} cannot be opened: {exc.strerror}") from None
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ClientKeyError(f"{source} is larger than {MAX_FILE_BYTES} bytes")
    try:
        doc = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ClientKeyError(f"{source} is no JSON document") from None
    data = _jwks_bytes(check_public_jwks(doc))
    if out.is_symlink() or not out.is_dir():
        raise ClientKeyError(f"{out} is a link or no folder")
    target = out / f"{client}.jwks.json"
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ClientKeyError(f"{target} is a link or no regular file")
    if target.is_file() and target.read_bytes() == data:
        return False
    _write_new(target, data, 0o644)
    return True
