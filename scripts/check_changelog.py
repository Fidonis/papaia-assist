"""The change log names the version the add-on delivers (PLT-37-A1).

``CHANGELOG.md`` in the repository root lists the releases, newest first, each
under a heading ``## [X.Y.Z] - YYYY-MM-DD``; the entry of a version that is
not tagged yet carries ``Unreleased`` instead of the date. The newest entry
must be the version of the add-on's manifest (``version``) and of
``pyproject.toml``, so release notes, package and image tag name one version.

Usage: uv run python scripts/check_changelog.py [--root PATH]
Exit codes: 0 clean, 1 findings, 2 invalid root.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = Path("CHANGELOG.md")
MANIFEST = Path("deploy/papaia-addon/papaia-app.yaml")
PYPROJECT = Path("pyproject.toml")

_ENTRY = re.compile(r"^## ")
_HEADING = re.compile(r"^## \[(\d+\.\d+\.\d+)\] - (?:\d{4}-\d{2}-\d{2}|Unreleased)$")


def manifest_version(root: Path) -> str | None:
    try:
        data = yaml.safe_load((root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    version = data.get("version") if isinstance(data, dict) else None
    return version if isinstance(version, str) else None


def project_version(root: Path) -> str | None:
    try:
        data = tomllib.loads((root / PYPROJECT).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    version = data.get("project", {}).get("version")
    return version if isinstance(version, str) else None


def findings(root: Path) -> list[str]:
    """What keeps the change log from naming the delivered version."""
    try:
        lines = (root / CHANGELOG).read_text(encoding="utf-8").splitlines()
    except OSError:
        return [f"{CHANGELOG}: missing"]
    entries = [(n, line) for n, line in enumerate(lines, 1) if _ENTRY.match(line)]
    if not entries:
        return [f"{CHANGELOG}: no entry `## [X.Y.Z] - YYYY-MM-DD`"]
    out = [
        f"{CHANGELOG}:{n}: heading is not `## [X.Y.Z] - YYYY-MM-DD` or `- Unreleased`: {line}"
        for n, line in entries
        if not _HEADING.match(line)
    ]
    newest = _HEADING.match(entries[0][1])
    manifest = manifest_version(root)
    project = project_version(root)
    if manifest is None:
        out.append(f"{MANIFEST}: no `version`")
    elif newest is not None and newest.group(1) != manifest:
        out.append(
            f"{CHANGELOG}:{entries[0][0]}: newest entry {newest.group(1)}, "
            f"manifest version {manifest}"
        )
    if project != manifest:
        out.append(f"{PYPROJECT}: version {project}, manifest version {manifest}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="The newest entry of CHANGELOG.md is the version of the add-on."
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root to check")
    args = parser.parse_args(argv)
    root: Path = args.root
    if not root.is_dir():
        print(f"check-changelog: not a directory: {root}", file=sys.stderr)
        return 2
    found = findings(root)
    for item in found:
        print(f"check-changelog: {item}", file=sys.stderr)
    if found:
        return 1
    print("check-changelog: the newest entry of CHANGELOG.md is the add-on's version.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
