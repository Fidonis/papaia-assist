"""The add-on's README is written in English (ASS-40-A6).

`deploy/papaia-addon/README.md` is the document an operator of any
installation reads; operator notes in German belong in `docs/operations.md`.
Quoted texts of the pages and messages (in quotation marks) and code may stay
German, since they name what the person or the operator sees.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "deploy" / "papaia-addon" / "README.md"

# Function words that occur in German prose and not in English prose.
GERMAN = frozenset(
    {
        "und", "der", "die", "das", "nicht", "wird", "werden", "ist", "sind", "mit",
        "für", "nach", "eine", "einer", "einem", "den", "dem", "des", "auf", "sich",
        "nur", "auch", "oder", "bei", "über", "zu", "im", "vom", "zum", "wie", "ohne",
    }
)  # fmt: skip
# Code spans and blocks, and quoted texts of pages and messages.
_QUOTED = re.compile(r"`[^`]*`|„[^“]*“|\"[^\"]*\"")
_FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
_WORD = re.compile(r"[A-Za-zÄÖÜäöüß]+")


def german_paragraphs(text: str) -> list[str]:
    """Paragraphs whose prose, outside code and quotes, carries German function words."""
    found = []
    for paragraph in _FENCE.sub("", text).split("\n\n"):
        prose = _QUOTED.sub(" ", paragraph)
        words = {w.lower() for w in _WORD.findall(prose)} & GERMAN
        if len(words) >= 2:  # noqa: PLR2004 - one word may be a name
            found.append(paragraph.strip().splitlines()[0])
    return found


def test_the_language_check_finds_a_german_paragraph() -> None:
    note = "Hinweis für den Betrieb: Nach dem Update ist nichts zu tun."
    assert german_paragraphs(f"Intro in English.\n\n{note}\n") == [note]


def test_quoted_page_texts_and_code_do_not_count() -> None:
    text = 'The person gets "Ein Teil der Inhalte ist nicht verwendet." and `die und`.\n'
    assert german_paragraphs(text) == []


@pytest.mark.req("OS-10")
def test_the_addon_readme_is_english() -> None:
    assert german_paragraphs(README.read_text(encoding="utf-8")) == []
