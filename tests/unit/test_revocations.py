"""The signed revocation list of papaia-lifecycle (security 1.12 no. 3, ASS-03-A3, SE-56).

papaia-lifecycle writes `revocations.json`, its Ed25519 signature and its
public key to one volume and issues the list anew every 15 s. The core mounts
that volume where the manifest asks for it and names the folder in
`PAPAIA_REVOCATIONS_DIR`. The kit reads it at least every 15 s, checks the
signature with the key beside it and never goes back to an older list.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from papaia_kit.authz import RevocationLoader, RevocationsUnavailableError
from standins.realm import StandInLifecycle

from app.auth.revocations import loader_from_env

RELOAD_S = 15.0
pytestmark = pytest.mark.req("SE-56")


class Clock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _publish(folder: Path, life: StandInLifecycle, data: bytes, signature: bytes) -> None:
    (folder / "revocations.pub.pem").write_bytes(life.public_pem())
    (folder / "revocations.json").write_bytes(data)
    (folder / "revocations.json.sig").write_bytes(signature)


def _loader(folder: Path, clock: Clock) -> RevocationLoader:
    return RevocationLoader(folder, clock=clock)


def test_a_signed_list_is_loaded_and_names_the_revoked_person(tmp_path: Path) -> None:
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, life, *life.document([("sub-ben", 1_799_999_990)], issued_at=1_799_999_995))
    current = _loader(tmp_path, clock).current()
    assert current is not None
    assert current.revoked("sub-ben", 1_799_999_000)
    assert not current.revoked("sub-anna", 1_799_999_000)


def test_without_a_list_nothing_is_loaded(tmp_path: Path) -> None:
    """The core without the profile `lifecycle`: an empty folder, or none at all."""
    assert _loader(tmp_path, Clock()).current() is None
    assert _loader(tmp_path / "not-mounted", Clock()).current() is None


def test_a_list_with_a_wrong_signature_is_not_taken(tmp_path: Path) -> None:
    life, other = StandInLifecycle(), StandInLifecycle()
    data, _ = life.document([("sub-ben", 1)])
    _publish(tmp_path, life, data, other.key.sign(data))
    # A list is there and none has verified: nobody can be checked.
    with pytest.raises(RevocationsUnavailableError):
        _loader(tmp_path, Clock()).current()


def test_a_changed_byte_breaks_the_signature(tmp_path: Path) -> None:
    life = StandInLifecycle()
    data, signature = life.document([("sub-ben", 1)])
    _publish(tmp_path, life, data.replace(b"sub-ben", b"sub-bem"), signature)
    with pytest.raises(RevocationsUnavailableError):
        _loader(tmp_path, Clock()).current()


def test_the_list_is_read_again_after_at_most_15_seconds(tmp_path: Path) -> None:
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, life, *life.document([]))
    loader = _loader(tmp_path, clock)
    first = loader.current()
    assert first is not None and not first.revoked("sub-ben", 0)
    _publish(tmp_path, life, *life.document([("sub-ben", 10)]))
    clock.now += RELOAD_S - 1
    assert loader.current() is first
    clock.now += 1
    again = loader.current()
    assert again is not None and again.revoked("sub-ben", 5)


def test_a_lower_sequence_number_is_refused_and_the_newer_list_kept(tmp_path: Path) -> None:
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, life, *life.document([("sub-ben", 10)], seq=7, issued_at=200))
    loader = _loader(tmp_path, clock)
    assert loader.current() is not None
    _publish(tmp_path, life, *life.document([], seq=6, issued_at=100))
    clock.now += RELOAD_S
    kept = loader.current()
    assert kept is not None and kept.seq == 7 and kept.revoked("sub-ben", 5)  # noqa: PLR2004


def test_a_broken_file_keeps_the_last_good_list(tmp_path: Path) -> None:
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, life, *life.document([("sub-ben", 10)]))
    loader = _loader(tmp_path, clock)
    assert loader.current() is not None
    bad = b'{"seq": 9, "issued_at": 1, "entries": [], "extra": 1}'
    _publish(tmp_path, life, bad, life.key.sign(bad))
    clock.now += RELOAD_S
    kept = loader.current()
    assert kept is not None and kept.revoked("sub-ben", 5)


def test_the_pinned_key_must_be_an_ed25519_key(tmp_path: Path) -> None:
    life = StandInLifecycle()
    _publish(tmp_path, life, *life.document([]))
    (tmp_path / "revocations.pub.pem").write_text("not a key")
    with pytest.raises(RevocationsUnavailableError):
        _loader(tmp_path, Clock()).current()


def test_an_old_list_stays_in_force_when_no_new_one_comes(tmp_path: Path) -> None:
    """papaia-lifecycle stopped, or its files are gone: who was revoked stays revoked."""
    life, clock = StandInLifecycle(), Clock()
    _publish(tmp_path, life, *life.document([("sub-ben", 10)]))
    loader = _loader(tmp_path, clock)
    assert loader.current() is not None
    for name in ("revocations.json", "revocations.json.sig", "revocations.pub.pem"):
        (tmp_path / name).unlink()
    clock.now += 86_400
    kept = loader.current()
    assert kept is not None and kept.revoked("sub-ben", 5)
    assert loader.problem is not None


def test_a_new_key_after_a_restore_is_taken_without_a_restart(tmp_path: Path) -> None:
    """The core signs with a new key after a restore; its list starts counting again."""
    old, new, clock = StandInLifecycle(), StandInLifecycle(), Clock()
    _publish(tmp_path, old, *old.document([], seq=900))
    loader = _loader(tmp_path, clock)
    first = loader.current()
    assert first is not None and not first.revoked("sub-ben", 5)
    _publish(tmp_path, new, *new.document([("sub-ben", 10)], seq=1))
    clock.now += RELOAD_S
    again = loader.current()
    assert again is not None and again.revoked("sub-ben", 5)


def test_the_folder_is_the_one_the_core_names(tmp_path: Path) -> None:
    """`PAPAIA_REVOCATIONS_DIR` alone is enough; the module's own variable goes first."""
    life, now = StandInLifecycle(), int(time.time())
    core, own = tmp_path / "core", tmp_path / "own"
    for folder, sub in ((core, "sub-ben"), (own, "sub-cem")):
        folder.mkdir()
        _publish(folder, life, *life.document([(sub, now)]))
    named = loader_from_env({"PAPAIA_REVOCATIONS_DIR": str(core)}).current()
    assert named is not None and named.revoked("sub-ben", now - 5)
    both = {"PAPAIA_REVOCATIONS_DIR": str(core), "ASSIST_REVOCATIONS_DIR": str(own)}
    mine = loader_from_env(both).current()
    assert mine is not None and mine.revoked("sub-cem", now - 5)
    # Without either variable: the path the core mounts by default.
    assert loader_from_env({}).directory == Path("/var/lib/papaia-security-state")
