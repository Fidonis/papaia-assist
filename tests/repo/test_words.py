"""The platform's word check over the page texts (ASS-44-A3, ADR 0045)."""

from __future__ import annotations

import check_words
import export_texts
import pytest


@pytest.mark.req("NF-11", "AR-18")
def test_the_export_of_the_page_texts_is_current() -> None:
    assert export_texts.main(["--check"]) == 0


@pytest.mark.req("NF-11", "AR-18")
def test_the_word_check_finds_nothing_new_and_nothing_stale() -> None:
    assert check_words.main() == 0


@pytest.mark.req("NF-11")
def test_titles_and_rows_have_their_kind_in_the_export() -> None:
    entries = {e["key"]: e for e in export_texts.build()["de"]}
    assert entries["title.chat"] == {"key": "title.chat", "text": "Gespräch", "kind": "title"}
    assert entries["nav.me"]["text"] == "Mein Bereich" and entries["nav.me"]["kind"] == "nav"
    assert entries["title.toolservers"]["text"] == "Anbindungen"
    coded = [e for e in entries.values() if e["kind"] == "message"]
    assert coded, "catalogue entries with a code are messages"
