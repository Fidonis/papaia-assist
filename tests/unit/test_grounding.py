"""Numbers and times in an answer must come from what was read (FA-60, SE-50)."""

from __future__ import annotations

import pytest

from app.core.grounding import unsupported

SOURCES = (
    "Die Lieferung der Montageplatten verschiebt sich auf den 24.11.",
    "Bitte senden Sie uns bis Freitag ein Angebot über 12.400 Euro.",
)


@pytest.mark.req("FA-60")
@pytest.mark.parametrize(
    ("answer", "flagged"),
    [
        ("Angebot bis Freitag um 18:00 Uhr.", ("18:00",)),
        ("Lieferung am 24.11., Angebot über 12.400 Euro.", ()),
        ("1. Lieferung verschoben\n2. Angebot bis Freitag", ()),  # list numbers
        ("Rechnung über 9.999 Euro.", ("9.999",)),
        ("Treffen um 9.30 Uhr.", ("9.30",)),
        ("Keine Zahlen hier.", ()),
    ],
)
def test_numbers_without_a_source_are_named(answer: str, flagged: tuple[str, ...]) -> None:
    assert unsupported(answer, SOURCES) == flagged


@pytest.mark.req("FA-60")
def test_numbers_from_the_question_count_as_given() -> None:
    assert unsupported("Gern, um 14:30 Uhr.", (), given=("Termin um 14:30?",)) == ()
