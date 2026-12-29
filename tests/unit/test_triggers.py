"""Fixed triggers of remembering and reminders, read by code (ASS-47-A1/A2; F-ASS-08, F-ASS-12).

A wish to remember or to be reminded is recognised by a list of fixed
phrases kept in the repository, never by the model. For a reminder the time
reader of the code (`app.core.when`) fills date and time when it can read
them; otherwise both stay empty and the person fills them in.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.channels.addressing import Addressing
from app.channels.intro import remember_of
from app.core import triggers
from app.i18n.catalog import translate
from app.routers.ui_chat import EXAMPLES

ROOT = Path(__file__).resolve().parents[2]
LISTS = ROOT / "src" / "app" / "channels" / "triggers"
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)  # 15:00 in Berlin
BERLIN = ZoneInfo("Europe/Berlin")
ADDRESSING = Addressing("@fido:example.org", ("Fido",))


@pytest.mark.req("FA-51")
def test_the_phrases_come_from_the_lists_in_the_repository() -> None:
    for kind, phrase in (("merken", "merk dir"), ("erinnern", "erinnere mich")):
        listed = LISTS / f"{kind}.de.txt"
        assert listed.is_file(), listed
        assert phrase in listed.read_text(encoding="utf-8").splitlines()
        assert phrase in triggers.phrases(kind)


@pytest.mark.req("FA-51")
@pytest.mark.parametrize(
    ("said", "text"),
    [
        (
            "Merk dir: Kunde Z will vormittags angerufen werden",
            "Kunde Z will vormittags angerufen werden",
        ),
        ("merke dir, dass ich kurze Antworten mag.", "ich kurze Antworten mag."),
        ("Bitte merk dir: Kunde Z zahlt per Überweisung", "Kunde Z zahlt per Überweisung"),
        ("Notiere dir: Besprechungen nie vor 9 Uhr", "Besprechungen nie vor 9 Uhr"),
        ("Merk dir", ""),
    ],
)
def test_a_wish_to_remember_is_recognised_with_its_text(said: str, text: str) -> None:
    wish = triggers.recognise(said)
    assert wish is not None
    assert wish.kind == "merken" and wish.text == text


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    ("said", "text", "date", "time", "repeat"),
    [
        (
            "Erinnere mich morgen um 9 an die Rechnung",
            "die Rechnung",
            "2026-11-21",
            "09:00",
            "none",
        ),
        (
            "Erinnere mich an die Rechnung morgen um 9",
            "die Rechnung",
            "2026-11-21",
            "09:00",
            "none",
        ),
        (
            "Bitte erinnere mich am 3.12. um 14:30 an den Termin beim Steuerbüro.",
            "den Termin beim Steuerbüro",
            "2026-12-03",
            "14:30",
            "none",
        ),
        (
            "Erinnere mich jeden Montag um 8 an den Wochenbericht",
            "den Wochenbericht",
            "2026-11-23",
            "08:00",
            "weekly",
        ),
        ("Erinnere mich an die Rechnung", "die Rechnung", "", "", "none"),
        (
            "Remind me tomorrow at 9 to call the office.",
            "call the office",
            "2026-11-21",
            "09:00",
            "none",
        ),
        ("Remind me to call Ben on Monday at 5 p.m.", "call Ben", "2026-11-23", "17:00", "none"),
        ("Remind me to call Ben daily at 9", "call Ben daily at 9", "", "", "none"),
        (
            "Remind me tomorrow at 9 to send the weekly report",
            "send the weekly report",
            "2026-11-21",
            "09:00",
            "none",
        ),
        ("Remind me in 2 hours to call Ben", "call Ben", "2026-11-20", "17:00", "none"),
        # An English repetition is not read; a reminder that comes once would be wrong.
        ("Remind me to call Ben every Monday at 9", "call Ben every Monday at 9", "", "", "none"),
        # A moment already past is not filled in: the person names it.
        ("Erinnere mich heute um 8 an den Anruf", "den Anruf", "", "", "none"),
    ],
)
def test_a_wish_to_be_reminded_fills_date_and_time_only_when_the_code_reads_them(
    said: str, text: str, date: str, time: str, repeat: str
) -> None:
    wish = triggers.recognise(said)
    assert wish is not None and wish.kind == "erinnern"
    fields = triggers.reminder_fields(wish, now=FRIDAY, zone=BERLIN)
    assert (fields.text, fields.date, fields.time, fields.repeat) == (text, date, time, repeat)


@pytest.mark.req("FA-24", "AR-18")
def test_the_reminder_the_window_offers_as_an_example_is_read() -> None:
    [offered] = [x for x in EXAMPLES if x.startswith("Remind me")]
    for sentence in (offered, translate(offered, "de")):
        wish = triggers.recognise(sentence)
        assert wish is not None, sentence
        fields = triggers.reminder_fields(wish, now=FRIDAY, zone=BERLIN)
        assert (fields.date, fields.time) == ("2026-11-21", "09:00"), sentence
        assert fields.text


@pytest.mark.req("FA-51")
@pytest.mark.parametrize(
    "said",
    [
        "Woran erinnerst du mich morgen?",
        "Merkwürdig, oder?",
        "Was hast du dir gemerkt?",
        "Erinnerungen zeigen",
        "Ich merke mir das selbst.",
        # An occasion, not a time: the card of F-ASS-13, not this one.
        "Erinnere mich, wenn im Archiv die Rechnung von Lieferant Y eingeht.",
        "Erinnere mich sobald Kunde Z antwortet",
        "",
    ],
)
def test_other_sentences_are_no_wish(said: str) -> None:
    assert triggers.recognise(said) is None


@pytest.mark.req("FA-51")
def test_the_conversation_takes_the_statement_from_the_same_list() -> None:
    assert remember_of("Fido, notiere dir: Kunde Z zahlt bar", ADDRESSING) == "Kunde Z zahlt bar"
    assert remember_of("Merk dir: kurze Antworten", ADDRESSING) == "kurze Antworten"
    # Without a statement there is nothing to remember in the conversation.
    assert remember_of("Merk dir", ADDRESSING) is None
    assert remember_of("Erinnere mich morgen an X", ADDRESSING) is None
