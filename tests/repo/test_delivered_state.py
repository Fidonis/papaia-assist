"""README and status document describe the delivered state (ASS-40-A6).

`scripts/check_delivered_state.py` (part of `make lint`, so of the CI job
`lint`) reads `README.md` and `docs/spec/STATUS.md`: no milestone label
(`M0` to `M9`), no phrase of the construction period, and every contract
generation they name equals the one the add-on's manifest requires.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_delivered_state.py"

MANIFEST = "requires:\n  addon_api: [17]\n"
README = "# papaia-assist\n\nThe add-on needs contract generation 17 of the core.\n"
STATUS = "# Status\n\nAusgelieferter Stand.\n"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_delivered_state", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_delivered_state"] = module
    spec.loader.exec_module(module)
    return module


def _repo(tmp_path: Path, *, readme: str = README, status: str = STATUS) -> Path:
    (tmp_path / "docs" / "spec").mkdir(parents=True)
    (tmp_path / "deploy" / "papaia-addon").mkdir(parents=True)
    (tmp_path / "deploy" / "papaia-addon" / "papaia-app.yaml").write_text(MANIFEST)
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    (tmp_path / "docs" / "spec" / "STATUS.md").write_text(status, encoding="utf-8")
    return tmp_path


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_ass_40_a6_readme_and_status_describe_the_delivered_state() -> None:
    """ASS-40-A6: the documents of this repository pass the check."""
    check = _script()
    assert [str(f) for f in check.findings(ROOT)] == []
    result = _run(ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_check_is_part_of_make_lint() -> None:
    make = (ROOT / "Makefile").read_text(encoding="utf-8")
    lint = next(line for line in make.splitlines() if line.startswith("lint:"))
    assert " check-delivered-state " in lint
    assert "\ncheck-delivered-state:" in make
    assert "scripts/check_delivered_state.py" in make


def test_a_clean_pair_of_documents_passes(tmp_path: Path) -> None:
    result = _run(_repo(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("readme", "status", "expected"),
    [
        (README + "Built in M0.\n", STATUS, "milestone label 'M0'"),
        (README, STATUS + "Bericht: `docs/spec/berichte/M6.md`.\n", "milestone label 'M6'"),
        (README, STATUS + "- Flow fehlt im Kern (AN1).\n", "stale phrase 'Flow fehlt im Kern'"),
        (README, STATUS + "**Kein Release-Kandidat**.\n", "stale phrase 'kein Release-Kandidat'"),
        (README + "> Status: in development.\n", STATUS, "stale phrase 'Status: in development'"),
        (README + "Channels: LibreChat.\n", STATUS, "stale phrase 'LibreChat'"),
        (
            README + "It needs contract generation 12.\n",
            STATUS,
            "contract generation 12, the manifest requires 17",
        ),
        (
            README,
            STATUS + "Vertragsgeneration 16 des Kerns.\n",
            "contract generation 16, the manifest requires 17",
        ),
    ],
)
def test_each_rule_fails_the_check(tmp_path: Path, readme: str, status: str, expected: str) -> None:
    root = _repo(tmp_path, readme=readme, status=status)
    result = _run(root)
    assert result.returncode == 1
    assert expected in result.stdout


def test_a_readme_without_the_contract_generation_fails(tmp_path: Path) -> None:
    result = _run(_repo(tmp_path, readme="# papaia-assist\n"))
    assert result.returncode == 1
    assert "names no contract generation (17)" in result.stdout


@pytest.mark.parametrize("word", ["MM0", "M10", "ASM1", "M1-A2", "docs/m6/raw"])
def test_other_words_with_m_and_a_digit_pass(tmp_path: Path, word: str) -> None:
    check = _script()
    assert check.scan("README.md", f"see {word} here\n", 17) == []


def test_a_missing_document_or_manifest_is_an_input_error(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "docs" / "spec" / "STATUS.md").unlink()
    assert _run(root).returncode == 2
    root2 = _repo(tmp_path / "b")
    (root2 / "deploy" / "papaia-addon" / "papaia-app.yaml").write_text("requires: {}\n")
    result = _run(root2)
    assert result.returncode == 2
    assert "requires.addon_api" in result.stderr
