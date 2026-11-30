"""The change log names the version the add-on delivers (PLT-37-A1).

`scripts/check_changelog.py` (part of `make lint`) reads `CHANGELOG.md`: the
newest entry is the version of the add-on's manifest and of `pyproject.toml`,
headed `## [X.Y.Z] - YYYY-MM-DD` or `## [X.Y.Z] - Unreleased` until the tag.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_changelog.py"
CHANGELOG = (
    "# Changelog\n\n## [0.2.0] - Unreleased\n\n### Added\n\n- x\n\n## [0.1.0] - 2026-12-01\n"
)


def _repo(tmp_path: Path, *, changelog: str | None = CHANGELOG, version: str = "0.2.0") -> Path:
    (tmp_path / "deploy" / "papaia-addon").mkdir(parents=True)
    (tmp_path / "deploy" / "papaia-addon" / "papaia-app.yaml").write_text(
        f"name: papaia-assist\nversion: {version}\n", encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "papaia-assist"\nversion = "{version}"\n', encoding="utf-8"
    )
    if changelog is not None:
        (tmp_path / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    return tmp_path


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.req("OS-10")
def test_the_change_log_of_this_repository_names_the_manifest_version() -> None:
    result = _run(ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_matching_change_log_passes(tmp_path: Path) -> None:
    result = _run(_repo(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_missing_change_log_fails(tmp_path: Path) -> None:
    assert _run(_repo(tmp_path, changelog=None)).returncode == 1


def test_a_newest_entry_other_than_the_manifest_version_fails(tmp_path: Path) -> None:
    result = _run(_repo(tmp_path, version="0.3.0"))
    assert result.returncode == 1
    assert "0.3.0" in result.stdout + result.stderr


def test_a_pyproject_version_other_than_the_manifest_fails(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "pyproject.toml").write_text('[project]\nversion = "0.1.9"\n', encoding="utf-8")
    assert _run(root).returncode == 1


@pytest.mark.parametrize(
    "heading",
    [
        "## 0.2.0",
        "## [0.2.0]",
        "## [0.2.0] - soon",
        "## [v0.2.0] - Unreleased",
        "## [0.2] - 2026-12-01",
    ],
)
def test_a_malformed_newest_heading_fails(tmp_path: Path, heading: str) -> None:
    result = _run(_repo(tmp_path, changelog=f"# Changelog\n\n{heading}\n\n- x\n"))
    assert result.returncode == 1, heading


def test_a_change_log_without_any_entry_fails(tmp_path: Path) -> None:
    assert _run(_repo(tmp_path, changelog="# Changelog\n")).returncode == 1


def test_a_root_that_is_no_directory_is_rejected(tmp_path: Path) -> None:
    assert _run(tmp_path / "missing").returncode == 2


def test_the_check_is_part_of_lint() -> None:
    make = (ROOT / "Makefile").read_text(encoding="utf-8")
    lint_line = next(line for line in make.splitlines() if line.startswith("lint:"))
    assert "check-changelog" in lint_line.split()
    assert "\ncheck-changelog:" in make
