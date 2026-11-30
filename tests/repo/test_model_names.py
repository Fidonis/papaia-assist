"""No model name and no reading of error texts in the product code (ASS-36-A4, PLT-41-A5).

The kit's static suite (`make check-static`) finds model and provider names in
string literals; this test holds the two rules of the model gateway that it
does not check: the aliases are the only model references, and an error is
classified by its status and structured fields, never by words in its text.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "app"
ADDON = Path(__file__).resolve().parents[2] / "deploy" / "papaia-addon" / "docker-compose.yml"
# Reading the body of a gateway answer as text, or testing it for a word.
TEXT_READ = re.compile(r"""\.text\.lower\(\)|["'](?:budget|rate limit|quota)["']\s+in\b""", re.I)


def _sources() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


@pytest.mark.req("AR-12", "FA-75")
def test_no_error_is_recognised_by_the_wording_of_its_text() -> None:
    found = [
        f"{p.relative_to(SRC)}:{n}"
        for p in _sources()
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if TEXT_READ.search(line)
    ]
    assert found == []


@pytest.mark.req("AR-12")
def test_the_package_names_only_the_aliases_of_the_gateway() -> None:
    text = ADDON.read_text(encoding="utf-8")
    models = re.findall(r"ASSIST_(?:PLANNER|READER)_MODEL:\s*(\S+)", text)
    # The core plans; the core names the reader alias for its own checks, assist-reader reads.
    assert models == ["papaia-chat", "papaia-structured", "papaia-structured"]
    assert "ASSIST_MODEL_MAX_CLASS: ${PAPAIA_ASSIST_MODEL_MAX_CLASS:-internal}" in text
