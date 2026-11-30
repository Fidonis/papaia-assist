"""Every decision record has a number of its own (ASS-40-A6).

A reference "ADR 0046" must name exactly one record: the number in the file
name, the front matter `adr:` and the heading agree, and no number is used
twice.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADR_DIR = ROOT / "docs" / "adr"
_NAME = re.compile(r"^(\d{4})-[a-z0-9-]+\.md$")


def _records() -> list[tuple[str, Path]]:
    out = []
    for path in sorted(ADR_DIR.glob("*.md")):
        match = _NAME.match(path.name)
        assert match, f"{path.name}: expected NNNN-slug.md"
        out.append((match.group(1), path))
    return out


def test_no_adr_number_is_used_twice() -> None:
    counts = Counter(number for number, _ in _records())
    assert {n: c for n, c in counts.items() if c > 1} == {}


def test_file_name_front_matter_and_heading_carry_the_same_number() -> None:
    for number, path in _records():
        if number == "0000":  # the template
            continue
        text = path.read_text(encoding="utf-8")
        _, front, body = text.split("---\n", 2)
        # Read as text: a YAML reader would take 0046 for an octal number.
        assert re.search(rf"^adr: {number}$", front, re.MULTILINE), path.name
        heading = next(line for line in body.splitlines() if line.startswith("# "))
        assert heading.startswith(f"# {number}. "), path.name
