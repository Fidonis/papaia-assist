"""The gate's master key in the add-on volume: made once, never replaced, owner-only (SE-04)."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from app.auth.sealed import KEY_BYTES, SealedStore, create_key_file
from app.services import main


@pytest.mark.req("SE-04")
def test_a_missing_key_is_made_readable_by_its_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "master.key"
    assert create_key_file(str(path)) is True
    assert len(path.read_bytes()) == KEY_BYTES
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert SealedStore.from_key_file(str(path)).key_version == 1


@pytest.mark.req("SE-04")
def test_an_existing_key_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "master.key"
    create_key_file(str(path))
    first = path.read_bytes()
    assert create_key_file(str(path)) is False
    assert path.read_bytes() == first


@pytest.mark.req("SE-04")
def test_an_existing_key_others_can_read_stops_the_step(tmp_path: Path) -> None:
    path = tmp_path / "master.key"
    path.write_bytes(b"k" * KEY_BYTES)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="readable by others"):
        create_key_file(str(path))


@pytest.mark.req("SE-04")
def test_an_existing_short_key_stops_the_step(tmp_path: Path) -> None:
    path = tmp_path / "master.key"
    path.write_bytes(b"short")
    path.chmod(0o600)
    with pytest.raises(ValueError, match="32 bytes"):
        create_key_file(str(path))


@pytest.mark.req("SE-04")
def test_the_one_shot_step_writes_into_the_key_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ASSIST_GRANT_KEY_DIR", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["main", "assist-gate-key"])
    assert main.main() == 0
    assert (tmp_path / "master.key").is_file()
    assert main.main() == 0
    assert capsys.readouterr().out.splitlines() == ["master key: created", "master key: kept"]


@pytest.mark.req("SE-04")
def test_the_one_shot_step_needs_the_key_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ASSIST_GRANT_KEY_DIR", raising=False)
    monkeypatch.setattr("sys.argv", ["main", "assist-gate-key"])
    with pytest.raises(SystemExit, match="ASSIST_GRANT_KEY_DIR"):
        main.main()


@pytest.mark.req("SE-04")
@pytest.mark.parametrize(
    "env",
    [{"ASSIST_GRANT_KEY_PROVIDER": "openbao"}, {"PAPAIA_SECURITY_PROFILE": "kritis"}],
)
def test_the_one_shot_step_writes_no_key_when_the_gate_takes_it_from_openbao(
    env: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Under kritis the gate refuses a key file (ADR 0026); an unused key is not made.
    monkeypatch.setenv("ASSIST_GRANT_KEY_DIR", str(tmp_path))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("sys.argv", ["main", "assist-gate-key"])
    assert main.main() == 0
    assert list(tmp_path.iterdir()) == []
    assert capsys.readouterr().out.splitlines() == ["master key: not used (openbao)"]


@pytest.mark.req("SE-04")
def test_the_one_shot_step_refuses_an_unknown_key_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ASSIST_GRANT_KEY_DIR", str(tmp_path))
    monkeypatch.setenv("ASSIST_GRANT_KEY_PROVIDER", "vault")
    monkeypatch.setattr("sys.argv", ["main", "assist-gate-key"])
    with pytest.raises(SystemExit, match="ASSIST_GRANT_KEY_PROVIDER"):
        main.main()
    assert list(tmp_path.iterdir()) == []
