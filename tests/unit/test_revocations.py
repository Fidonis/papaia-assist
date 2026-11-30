"""Loader of the signed revocation list (security 1.12 no. 3, ASS-03-A3, SE-56).

papaia-lifecycle writes `revocations.json` and its Ed25519 signature to the
read-only volume `papaia-security-state` and issues it anew every 15 s. The
module reloads it at least every 15 s, checks the signature against the pinned
key and never goes back to a lower sequence number.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from standins.realm import StandInLifecycle

from app.auth.revocations import RELOAD_S, RevocationLoader, load_public_key

pytestmark = pytest.mark.req("SE-56")


class Clock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _publish(folder: Path, data: bytes, signature: bytes) -> None:
    (folder / "revocations.json").write_bytes(data)
    (folder / "revocations.json.sig").write_bytes(signature)


def _loader(folder: Path, lifecycle: StandInLifecycle, clock: Clock) -> RevocationLoader:
    key_file = folder / "pinned.pem"
    key_file.write_bytes(lifecycle.public_pem())
    return RevocationLoader(folder, load_public_key(key_file), clock=clock)


def test_a_signed_list_is_loaded_and_names_the_revoked_person(tmp_path: Path) -> None:
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, *life.document([("sub-ben", 1_799_999_990)], issued_at=1_799_999_995))
    current = _loader(tmp_path, life, clock).current()
    assert current is not None
    assert current.revoked("sub-ben", 1_799_999_000)
    assert not current.revoked("sub-anna", 1_799_999_000)


def test_without_a_list_nothing_is_loaded(tmp_path: Path) -> None:
    life = StandInLifecycle()
    assert _loader(tmp_path, life, Clock()).current() is None


def test_a_list_with_a_wrong_signature_is_not_taken(tmp_path: Path) -> None:
    life, other = StandInLifecycle(), StandInLifecycle()
    data, _ = life.document([("sub-ben", 1)])
    _publish(tmp_path, data, other.key.sign(data))
    assert _loader(tmp_path, life, Clock()).current() is None


def test_a_changed_byte_breaks_the_signature(tmp_path: Path) -> None:
    life = StandInLifecycle()
    data, signature = life.document([("sub-ben", 1)])
    _publish(tmp_path, data.replace(b"sub-ben", b"sub-bem"), signature)
    assert _loader(tmp_path, life, Clock()).current() is None


def test_the_list_is_read_again_after_at_most_15_seconds(tmp_path: Path) -> None:
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, *life.document([]))
    loader = _loader(tmp_path, life, clock)
    first = loader.current()
    assert first is not None and not first.revoked("sub-ben", 0)
    _publish(tmp_path, *life.document([("sub-ben", 10)]))
    clock.now += RELOAD_S - 1
    assert loader.current() is first
    clock.now += 1
    again = loader.current()
    assert again is not None and again.revoked("sub-ben", 5)
    assert RELOAD_S <= 15  # noqa: PLR2004


def test_a_lower_sequence_number_is_refused_and_the_newer_list_kept(tmp_path: Path) -> None:
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, *life.document([("sub-ben", 10)], seq=7))
    loader = _loader(tmp_path, life, clock)
    assert loader.current() is not None
    _publish(tmp_path, *life.document([], seq=6))
    clock.now += RELOAD_S
    kept = loader.current()
    assert kept is not None and kept.seq == 7 and kept.revoked("sub-ben", 5)  # noqa: PLR2004


def test_a_broken_file_keeps_the_last_good_list(tmp_path: Path) -> None:
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, *life.document([("sub-ben", 10)]))
    loader = _loader(tmp_path, life, clock)
    assert loader.current() is not None
    bad = b'{"seq": 9, "issued_at": 1, "entries": [], "extra": 1}'
    _publish(tmp_path, bad, life.key.sign(bad))
    clock.now += RELOAD_S
    kept = loader.current()
    assert kept is not None and kept.revoked("sub-ben", 5)


def test_the_pinned_key_must_be_an_ed25519_key(tmp_path: Path) -> None:
    key_file = tmp_path / "pinned.pem"
    key_file.write_text("not a key")
    with pytest.raises(ValueError, match="Ed25519"):
        load_public_key(key_file)
