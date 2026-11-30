"""Only the product documents, the change log and AGENTS.md may sit as Markdown in the root."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_root_markdown.py"
ALLOWED = (
    "AGENTS.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "README.md",
    "SECURITY.md",
    "THIRD_PARTY_LICENSES.md",
)


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )


def _repository(tmp_path: Path, names: tuple[str, ...]) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in names:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# title\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "--", *names], check=True)
    return tmp_path


def test_repository_root_holds_only_the_allowed_markdown_files() -> None:
    result = _run(ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_allowed_files_and_nested_markdown_pass(tmp_path: Path) -> None:
    repo = _repository(tmp_path, (*ALLOWED, "docs/notes.md", "docs/adr/0001-x.md"))
    result = _run(repo)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_change_log_is_allowed_in_the_root(tmp_path: Path) -> None:
    repo = _repository(tmp_path, ("README.md", "CHANGELOG.md"))
    result = _run(repo)
    assert result.returncode == 0, result.stdout + result.stderr


def test_agents_md_is_a_short_pointer_to_the_contribution_guide() -> None:
    # A neutral entry point: what the repository is, the commands, the layout
    # and the conventions; the rules themselves stay in CONTRIBUTING.md and
    # docs/engineering.md.
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert 10 <= len(text.splitlines()) <= 25
    assert "(CONTRIBUTING.md)" in text
    assert "(docs/engineering.md)" in text
    for target in ("make lint", "make test"):
        assert target in text, target


def test_a_seeded_root_markdown_file_fails(tmp_path: Path) -> None:
    repo = _repository(tmp_path, (*ALLOWED, "NOTES.md"))
    result = _run(repo)
    assert result.returncode == 1
    assert "NOTES.md" in result.stdout + result.stderr


def test_an_untracked_root_markdown_file_fails(tmp_path: Path) -> None:
    repo = _repository(tmp_path, ALLOWED)
    (repo / "HANDBOOK.markdown").write_text("# title\n", encoding="utf-8")
    result = _run(repo)
    assert result.returncode == 1
    assert "HANDBOOK.markdown" in result.stdout + result.stderr


def test_name_variants_of_an_allowed_file_fail(tmp_path: Path) -> None:
    # Distinct spellings only: a case-insensitive file system folds README.MD
    # into README.md.
    repo = _repository(tmp_path, (*ALLOWED, "README.markdown", "SECURITY.md.md"))
    result = _run(repo)
    assert result.returncode == 1
    output = result.stdout + result.stderr
    assert "README.markdown" in output
    assert "SECURITY.md.md" in output


def test_an_ignored_root_markdown_file_is_out_of_scope(tmp_path: Path) -> None:
    repo = _repository(tmp_path, ALLOWED)
    (repo / ".gitignore").write_text("LOCAL.md\n", encoding="utf-8")
    (repo / "LOCAL.md").write_text("# title\n", encoding="utf-8")
    result = _run(repo)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_root_that_is_no_directory_is_rejected(tmp_path: Path) -> None:
    result = _run(tmp_path / "missing")
    assert result.returncode == 2


def test_the_check_is_part_of_lint() -> None:
    make = (ROOT / "Makefile").read_text(encoding="utf-8")
    lint_line = next(line for line in make.splitlines() if line.startswith("lint:"))
    assert "check-root-markdown" in lint_line.split()
    assert "\ncheck-root-markdown:" in make
