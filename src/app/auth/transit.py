"""The gate's master key in OpenBao Transit (SE-04; ADR 0027).

Envelope encryption as in `sealed.py`: a fresh AES-256-GCM data key per grant.
The data key is wrapped by Transit, never by a key Assist holds; grant, person
and target are the associated data on both layers. Under the profile kritis a
key file is refused and Transit is reached over https only.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.auth.sealed import NONCE_BYTES, SealedRow, SealedStore, SealError, _aad


class TransitError(RuntimeError):
    """Transit refused or did not answer; the message names no secret."""


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


class TransitSealer:
    def __init__(self, http: httpx.AsyncClient, *, token: str, key: str) -> None:
        self.http, self._token, self.key = http, token, key

    async def _call(self, op: str, body: dict[str, str]) -> dict[str, Any]:
        try:
            r = await self.http.post(
                f"/v1/transit/{op}/{self.key}", json=body, headers={"X-Vault-Token": self._token}
            )
        except httpx.HTTPError:
            raise TransitError(f"transit {op} did not answer") from None
        if r.status_code == httpx.codes.BAD_REQUEST and op == "decrypt":
            raise SealError("sealed credential does not open in this context")
        if r.status_code != httpx.codes.OK:
            raise TransitError(f"transit {op} refused with {r.status_code}")
        return dict(r.json()["data"])

    async def seal(self, *, grant_id: str, person: str, target: str, secret: bytes) -> SealedRow:
        aad = _aad(grant_id, person, target)
        data_key = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(NONCE_BYTES)
        wrapped = await self._call(
            "encrypt", {"plaintext": _b64(data_key), "associated_data": _b64(aad)}
        )
        ciphertext = str(wrapped["ciphertext"])
        return SealedRow(
            ciphertext=AESGCM(data_key).encrypt(nonce, secret, aad),
            nonce=nonce,
            wrapped_key=ciphertext.encode(),
            key_nonce=b"",  # empty: wrapped by Transit, not by a local key
            key_version=int(ciphertext.split(":")[1].removeprefix("v")),
        )

    async def open(self, row: SealedRow, *, grant_id: str, person: str, target: str) -> bytes:
        aad = _aad(grant_id, person, target)
        plain = await self._call(
            "decrypt", {"ciphertext": row.wrapped_key.decode(), "associated_data": _b64(aad)}
        )
        try:
            data_key = base64.b64decode(plain["plaintext"])
            return AESGCM(data_key).decrypt(row.nonce, row.ciphertext, aad)
        except (InvalidTag, ValueError) as exc:
            raise SealError("sealed credential does not open in this context") from exc


def _private_file(path: str) -> str:
    f = Path(path)
    if not f.is_file():
        raise ValueError(f"{path} is missing")
    if f.stat().st_mode & 0o077:
        raise ValueError(f"{path} is readable by others")
    return f.read_text().strip()


def sealer_from_env(env: Mapping[str, str]) -> SealedStore | TransitSealer:
    """`ASSIST_GRANT_KEY_PROVIDER`: file (default) or openbao; kritis only openbao."""
    from app.security_profile import profile_of  # noqa: PLC0415

    kritis = profile_of(env) == "kritis"
    provider = env.get("ASSIST_GRANT_KEY_PROVIDER", "") or "file"
    if provider == "file":
        if kritis:
            raise ValueError("kritis refuses a key file: set ASSIST_GRANT_KEY_PROVIDER=openbao")
        return SealedStore.from_key_file(f"{env['ASSIST_GRANT_KEY_DIR']}/master.key")
    if provider != "openbao":
        raise ValueError("ASSIST_GRANT_KEY_PROVIDER must be file or openbao")
    url = env.get("ASSIST_OPENBAO_URL", "")
    if not url:
        raise ValueError("ASSIST_OPENBAO_URL is not set")
    if kritis and not url.startswith("https://"):
        raise ValueError("kritis reaches OpenBao over https only")
    token = _private_file(env.get("ASSIST_OPENBAO_TOKEN_FILE", "") or "/missing")
    http = httpx.AsyncClient(
        base_url=url, timeout=10, verify=env.get("ASSIST_OPENBAO_CA_FILE") or True
    )
    return TransitSealer(http, token=token, key=env.get("ASSIST_OPENBAO_KEY", "") or "assist-gate")
