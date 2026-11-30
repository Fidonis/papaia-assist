"""Only the product documents, the change log and AGENTS.md may sit as Markdown in the root.

Every other document belongs under ``docs/``. The check covers what git would
version: tracked files that still exist and new files that are not ignored.

Usage: uv run python scripts/check_root_markdown.py [--root PATH]
Exit codes: 0 clean, 1 a file outside the allowed set, 2 invalid root.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The product documents and the change log of the releases (PLT-37-A1), and
# AGENTS.md as a short neutral pointer to CONTRIBUTING.md.
ALLOWED = frozenset(
    {
        "AGENTS.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "README.md",
        "SECURITY.md",
        "THIRD_PARTY_LICENSES.md",
    }
)
MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})


def root_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "-z", "--", ":(top,glob)*"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    names = {p for p in out.split("\0") if p and "/" not in p}
    return sorted(n for n in names if (root / n).is_file())


def violations(root: Path) -> list[str]:
    return [
        name
        for name in root_files(root)
        if Path(name).suffix.lower() in MARKDOWN_SUFFIXES and name not in ALLOWED
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Only the product documents, the change log and AGENTS.md may sit as "
            "Markdown files in the repository root."
        )
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root to check")
    args = parser.parse_args(argv)
    root: Path = args.root
    if not root.is_dir():
        print(f"check-root-markdown: not a directory: {root}", file=sys.stderr)
        return 2
    found = violations(root)
    if found:
        allowed = ", ".join(sorted(ALLOWED))
        print(
            f"Markdown files in the repository root other than {allowed} (move them under docs/):",
            file=sys.stderr,
        )
        for name in found:
            print(f"  {name}", file=sys.stderr)
        return 1
    print("check-root-markdown: only the allowed Markdown files in the repository root.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
