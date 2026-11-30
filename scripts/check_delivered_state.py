"""README and status document describe the delivered state (ASS-40-A6).

The two documents a reader opens first, ``README.md`` and
``docs/spec/STATUS.md``, must describe what the add-on delivers, not the
history of its construction. The check fails on

* a milestone label ``M0`` to ``M9`` (as a word, also in a file name such as
  ``M6.md``);
* a phrase of the construction period that no longer holds (``STALE``);
* a contract generation of the core that differs from the one the add-on's
  manifest requires (``requires.addon_api``), and a README that names none.

Usage: uv run python scripts/check_delivered_state.py [--root PATH]
Exit codes: 0 clean, 1 findings, 2 a document or the manifest cannot be read.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
README = Path("README.md")
STATUS = Path("docs/spec/STATUS.md")
MANIFEST = Path("deploy/papaia-addon/papaia-app.yaml")
DOCUMENTS = (README, STATUS)

_MILESTONE = re.compile(r"(?<![\w-])M[0-9](?![\w-])")
# "contract generation 17", "generation 16", "Vertragsgeneration 17", "Generation 12".
_GENERATION = re.compile(r"generation\s+(\d+)", re.IGNORECASE)

# Phrases of the construction period: reasons that no longer hold, the
# pre-release status line, and abilities that are not part of the delivery
# (deferred channels and assistant kinds). Matched without regard to case.
STALE: tuple[str, ...] = (
    "Flow fehlt im Kern",
    "kein Release-Kandidat",
    "Nothing is released",
    "Status: in development",
    "Nächster Schritt",
    "Etappe",
    "Gesamtbericht",
    "LibreChat",
    "function mailbox",
    "Three kinds of assistants",
    "assistants of colleagues",
    "sorts mail",
    "finds meeting slots",
)


class InputError(RuntimeError):
    """A document or the manifest is missing or not readable."""


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    text: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.text}"


def manifest_generation(root: Path) -> int:
    """The highest contract generation the manifest requires of the core."""
    path = root / MANIFEST
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise InputError(f"{MANIFEST}: {exc}") from None
    requires = data.get("requires") if isinstance(data, dict) else None
    api = requires.get("addon_api") if isinstance(requires, dict) else None
    generations: list[int] = []
    if isinstance(api, list):
        generations = [g for g in api if isinstance(g, int) and not isinstance(g, bool)]
    if not generations or len(generations) != len(api or []):
        raise InputError(f"{MANIFEST}: requires.addon_api is not a list of generations")
    return max(generations)


def scan(name: str, text: str, generation: int) -> list[Finding]:
    """Findings of one document; ``name`` is the path shown in each finding."""
    out: list[Finding] = []
    lowered = [p.lower() for p in STALE]
    for number, line in enumerate(text.splitlines(), start=1):
        for m in _MILESTONE.finditer(line):
            out.append(Finding(name, number, f"milestone label {m.group(0)!r}"))
        low = line.lower()
        for phrase, needle in zip(STALE, lowered, strict=True):
            if needle in low:
                out.append(Finding(name, number, f"stale phrase {phrase!r}"))
        for m in _GENERATION.finditer(line):
            if int(m.group(1)) != generation:
                out.append(
                    Finding(
                        name,
                        number,
                        f"contract generation {m.group(1)}, the manifest requires {generation}",
                    )
                )
    return out


def findings(root: Path) -> list[Finding]:
    generation = manifest_generation(root)
    out: list[Finding] = []
    for rel in DOCUMENTS:
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except OSError as exc:
            raise InputError(f"{rel}: {exc}") from None
        out.extend(scan(str(rel), text, generation))
        if rel == README and not _GENERATION.search(text):
            out.append(Finding(str(rel), 0, f"names no contract generation ({generation})"))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root to check")
    args = parser.parse_args(argv)
    try:
        found = findings(args.root)
    except InputError as exc:
        print(f"check-delivered-state: {exc}", file=sys.stderr)
        return 2
    for f in found:
        print(f"check-delivered-state: {f}")
    if found:
        print(
            f"check-delivered-state: {len(found)} finding(s); README and status document "
            "describe the delivered state (ASS-40-A6)",
            file=sys.stderr,
        )
        return 1
    print("check-delivered-state: README and status document describe the delivered state")
    return 0


if __name__ == "__main__":
    sys.exit(main())
