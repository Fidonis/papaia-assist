"""The step that hands the core's audit certificate to assist-api (ADR 0051).

assist-audit-init runs `integration/assist-audit/copy-client.sh` before every
start: it copies `ca.crt`, `client.crt` and `client.key` of the core's folder
`infra/audit/clients/papaia-assist` for the account assist-api runs as. The
script runs here as the calling account, which stands in for that account; in
the container root reads the key with DAC_OVERRIDE and hands the copy over
with CHOWN. Without the certificate it never stops the start.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "papaia-addon" / "integration" / "assist-audit" / "copy-client.sh"
FILES = ("ca.crt", "client.crt", "client.key")

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")


def _owner() -> str:
    return f"{os.getuid()}:{os.getgid()}"


def _run(source: Path, target: Path, *more: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(SCRIPT), str(source), str(target), *more],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def _issued(folder: Path, mark: str) -> None:
    """The folder as the core writes it: the key 0600, the certificates 0644."""
    folder.mkdir(mode=0o700, exist_ok=True)
    for name in FILES:
        (folder / name).write_text(f"{name} {mark}\n", encoding="ascii")
        (folder / name).chmod(0o600 if name == "client.key" else 0o644)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.req("OP-01", "SE-52")
def test_all_three_files_are_copied_for_the_account_of_assist_api(tmp_path: Path) -> None:
    source, target = tmp_path / "papaia-assist", tmp_path / "copy" / "client"
    target.parent.mkdir()
    _issued(source, "first")
    done = _run(source, target, _owner())
    assert done.returncode == 0, done.stderr
    assert sorted(p.name for p in target.iterdir()) == sorted(FILES)
    for name in FILES:
        assert (target / name).read_text(encoding="ascii") == f"{name} first\n"
        assert (target / name).stat().st_uid == os.getuid()
    # The key stays private to that account; the folder too.
    assert _mode(target) == 0o700
    assert _mode(target / "client.key") == 0o600
    assert _mode(target / "client.crt") == _mode(target / "ca.crt") == 0o644
    # Staged and renamed into place: nothing half-written is left beside it.
    assert [p.name for p in target.parent.iterdir()] == ["client"]


@pytest.mark.req("OP-01", "SE-52")
def test_a_replaced_certificate_replaces_the_copy_at_the_next_start(tmp_path: Path) -> None:
    source, target = tmp_path / "papaia-assist", tmp_path / "copy" / "client"
    target.parent.mkdir()
    _issued(source, "first")
    assert _run(source, target, _owner()).returncode == 0
    before = (target / "client.crt").stat().st_ino
    _issued(source, "second")
    assert _run(source, target, _owner()).returncode == 0
    assert (target / "client.key").read_text(encoding="ascii") == "client.key second\n"
    # A new file, so a running assist-api notices the change and reads it again.
    assert (target / "client.crt").stat().st_ino != before


@pytest.mark.req("OP-01", "SE-52")
@pytest.mark.parametrize("problem", ["missing", "link", "folder"])
def test_without_a_usable_set_no_copy_is_left_and_the_start_goes_on(
    tmp_path: Path, problem: str
) -> None:
    source, target = tmp_path / "papaia-assist", tmp_path / "copy" / "client"
    target.parent.mkdir()
    _issued(source, "first")
    assert _run(source, target, _owner()).returncode == 0
    # A replaced certificate no longer counts at papaia-audit: the old copy goes.
    elsewhere = tmp_path / "elsewhere.key"
    elsewhere.write_text("not the core's\n", encoding="ascii")
    if problem == "missing":
        (source / "client.key").unlink()
    elif problem == "link":
        (source / "client.key").unlink()
        (source / "client.key").symlink_to(elsewhere)
    else:
        (source / "ca.crt").unlink()
        (source / "ca.crt").mkdir()
    done = _run(source, target, _owner())
    assert done.returncode == 0
    assert not target.exists()
    assert [p.name for p in target.parent.iterdir()] == []
    assert "papaia-ctl audit cert papaia-assist" in done.stderr
    assert "the audit rows wait in the outbox" in done.stderr


@pytest.mark.req("OP-01")
def test_an_empty_folder_from_docker_starts_without_a_copy(tmp_path: Path) -> None:
    """Docker creates the bound folder empty when the core issued nothing yet."""
    source, target = tmp_path / "papaia-assist", tmp_path / "copy" / "client"
    source.mkdir()
    target.parent.mkdir()
    done = _run(source, target, _owner())
    assert done.returncode == 0
    assert not target.exists()


def test_the_step_is_called_with_its_three_arguments(tmp_path: Path) -> None:
    done = _run(tmp_path, tmp_path / "client")
    assert done.returncode == 2
    assert "usage" in done.stderr
