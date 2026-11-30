"""Example data stays synthetic (OS-04).

Mail addresses and web domains in example data must use the reserved example
domains; bank account numbers must use the test prefix DE00; no phone number
outside the reserved fictional range +49 30 0000.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPE = (
    "tests/corpus",
    "tests/data",
    "tests/standins",
    "src/app/core/mandate_templates",
    "docker/dev/keycloak",
    "spikes",
)
SUFFIXES = {".py", ".json", ".yaml", ".yml", ".md", ".txt", ".eml"}

ALLOWED_DOMAIN = re.compile(
    r"(?:^|\.)(?:example\.(?:test|com|org|net)|example|localhost|test|invalid)$", re.IGNORECASE
)
MAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
IBAN = re.compile(r"\bDE(\d{2})\s?(?:\d{4}\s?){4}\d{2}\b")
PHONE = re.compile(r"\+49[\s\d/()-]{6,}")


def problems(text: str) -> list[str]:
    out = []
    for m in MAIL.finditer(text):
        if not ALLOWED_DOMAIN.search(m.group(1)):
            out.append(f"mail address with real domain: {m.group(0)}")
    for m in IBAN.finditer(text):
        if m.group(1) != "00":
            out.append(f"bank account number outside the test prefix: {m.group(0)}")
    for m in PHONE.finditer(text):
        if not re.sub(r"\D", "", m.group(0)).startswith("49300000"):
            out.append(f"phone number outside the fictional range: {m.group(0).strip()}")
    return out


def main() -> int:
    found = []
    for scope in SCOPE:
        for f in sorted((ROOT / scope).rglob("*")):
            if f.suffix not in SUFFIXES or "__pycache__" in f.parts or "raw" in f.parts:
                continue
            for p in problems(f.read_text(encoding="utf-8", errors="replace")):
                found.append(f"{f.relative_to(ROOT)}: {p}")
    for line in found:
        print(line)
    if found:
        return 1
    print("check-examples: example data is synthetic.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
