"""The signed revocation list of papaia-lifecycle (security 1.12 no. 3; ASS-03-A3).

papaia-lifecycle writes `revocations.json` and `revocations.json.sig` (64 raw
Ed25519 bytes over the exact file) to the volume `papaia-security-state`,
which assist-api mounts read-only, and issues the list anew every 15 s. The
loader reads it at least every 15 s, checks the signature against the key
pinned in the configuration and hands the parsed list to the kit's check
chain (step 5): a listed `sub` with `iat < since` is refused.

A list that is missing, does not verify, does not parse or carries a lower
sequence number than the one already loaded is not taken; the last good list
stays in use and its age grows, which doctor reports as
`revocations_age_seconds`.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from papaia_kit.authz import RevocationList

log = logging.getLogger(__name__)

FILE = "revocations.json"
SIGNATURE = "revocations.json.sig"
RELOAD_S = 15.0
# 100 000 entries of at most 255 + 64 characters stay below this.
MAX_BYTES = 48 * 1024 * 1024
SIGNATURE_BYTES = 64


def load_public_key(path: Path | str) -> Ed25519PublicKey:
    """The pinned public key of papaia-lifecycle (PEM, SubjectPublicKeyInfo)."""
    try:
        key = load_pem_public_key(Path(path).read_bytes())
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError("the revocation key must be an Ed25519 public key in PEM") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("the revocation key must be an Ed25519 public key in PEM")
    return key


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate member")
        result[key] = value
    return result


class RevocationLoader:
    """Source of the current revocation list for `CheckChain(revocations=...)`."""

    def __init__(
        self,
        directory: Path | str,
        public_key: Ed25519PublicKey,
        *,
        clock: Callable[[], float] = time.time,
        reload_s: float = RELOAD_S,
    ) -> None:
        if not 0 < reload_s <= RELOAD_S:
            raise ValueError(f"the list is read again at least every {RELOAD_S:g} s")
        self._dir = Path(directory)
        self._key = public_key
        self._clock = clock
        self._reload_s = reload_s
        self._current: RevocationList | None = None
        self._checked: float | None = None
        self._lock = threading.Lock()

    def current(self) -> RevocationList | None:
        """The last good list; read again when the last attempt is 15 s old."""
        with self._lock:
            now = self._clock()
            if self._checked is None or now - self._checked >= self._reload_s:
                self._checked = now
                self._reload()
            return self._current

    def _reload(self) -> None:
        try:
            loaded = self._read()
        except (OSError, ValueError) as exc:
            # Only the kind of the defect: the file may name persons.
            log.warning("revocation list not taken: %s", type(exc).__name__)
            return
        if loaded is None:
            return
        if self._current is not None and loaded.seq < self._current.seq:
            log.warning("revocation list not taken: lower sequence number")
            return
        self._current = loaded

    def _read(self) -> RevocationList | None:
        path = self._dir / FILE
        if not path.exists():
            return None
        with path.open("rb") as fh:
            data = fh.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("revocation list too large")
        signature = (self._dir / SIGNATURE).read_bytes()
        if len(signature) != SIGNATURE_BYTES:
            raise ValueError("signature must be 64 bytes")
        try:
            self._key.verify(signature, data)
        except InvalidSignature:
            raise ValueError("signature does not verify") from None
        document = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
        return RevocationList.from_dict(document)


class PinnedSource:
    """The revocation source of the service: the loader once the pinned key is there.

    Until the key file can be read (papaia-lifecycle not installed yet) no list
    is loaded and step 5 of the chain is skipped; the chain's
    `revocation_status()` then says `not_loaded`. The key is tried again at
    most every 15 s.
    """

    def __init__(
        self,
        directory: Path | str,
        key_file: Path | str,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._dir, self._key_file, self._clock = Path(directory), Path(key_file), clock
        self._loader: RevocationLoader | None = None
        self._tried: float | None = None
        self._lock = threading.Lock()

    def __call__(self) -> RevocationList | None:
        with self._lock:
            if self._loader is None:
                now = self._clock()
                if self._tried is not None and now - self._tried < RELOAD_S:
                    return None
                self._tried = now
                try:
                    key = load_public_key(self._key_file)
                except ValueError:
                    log.warning("revocation key not readable; no revocation list loaded")
                    return None
                self._loader = RevocationLoader(self._dir, key, clock=self._clock)
            loader = self._loader
        return loader.current()
