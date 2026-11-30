"""Sealed store for delegated credentials outside Keycloak (SE-04).

Envelope encryption with AES-256-GCM: a fresh data key per credential, wrapped
by the master key. Both layers bind the grant, the person and the target as
associated data, so a row copied to another grant, person or target does not
open, and a database dump holds no usable credential.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
NONCE_BYTES = 12


class SealError(ValueError):
    pass


@dataclass(frozen=True)
class SealedRow:
    ciphertext: bytes
    nonce: bytes
    wrapped_key: bytes
    key_nonce: bytes
    key_version: int


def create_key_file(path: str) -> bool:
    """Write a fresh master key of 32 bytes, readable only by its owner, unless one exists.

    Returns True when a key was written. An existing key is never replaced (the sealed
    grants would no longer open) and must pass the same checks as at the gate's start,
    so a key that others can read or that is short stops the step instead.
    """
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        SealedStore.from_key_file(path)
        return False
    with os.fdopen(fd, "wb") as f:
        f.write(AESGCM.generate_key(bit_length=KEY_BYTES * 8))
    return True


def _aad(grant_id: str, person: str, target: str) -> bytes:
    return "\x1f".join(("assist-grant-v1", grant_id, person, target)).encode()


class SealedStore:
    def __init__(self, master_key: bytes, key_version: int = 1) -> None:
        if len(master_key) != KEY_BYTES:
            raise ValueError("master key must be 32 bytes")
        self._master = AESGCM(master_key)
        self.key_version = key_version

    @classmethod
    def from_key_file(cls, path: str) -> SealedStore:
        """The master key from a file of 32 bytes readable only by its owner.

        Fail-closed: a missing, short or group/world-readable file stops the start.
        """
        from pathlib import Path  # noqa: PLC0415

        f = Path(path)
        if not f.is_file():
            raise ValueError("master key file is missing")
        if f.stat().st_mode & 0o077:
            raise ValueError("master key file is readable by others")
        return cls(f.read_bytes())

    @classmethod
    def with_new_master_key(cls) -> SealedStore:
        return cls(AESGCM.generate_key(bit_length=256))

    def seal(self, *, grant_id: str, person: str, target: str, secret: bytes) -> SealedRow:
        aad = _aad(grant_id, person, target)
        data_key = AESGCM.generate_key(bit_length=256)
        nonce, key_nonce = os.urandom(NONCE_BYTES), os.urandom(NONCE_BYTES)
        return SealedRow(
            ciphertext=AESGCM(data_key).encrypt(nonce, secret, aad),
            nonce=nonce,
            wrapped_key=self._master.encrypt(key_nonce, data_key, aad),
            key_nonce=key_nonce,
            key_version=self.key_version,
        )

    def open(self, row: SealedRow, *, grant_id: str, person: str, target: str) -> bytes:
        aad = _aad(grant_id, person, target)
        try:
            data_key = self._master.decrypt(row.key_nonce, row.wrapped_key, aad)
            return AESGCM(data_key).decrypt(row.nonce, row.ciphertext, aad)
        except InvalidTag as exc:
            raise SealError("sealed credential does not open in this context") from exc
