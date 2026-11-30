"""A fixed phrase of remembering leads to the card "Merken?" without the model (ASS-47-A1).

The test model answers without a tool call. "Merk dir: …" is recognised by
the code from the fixed list in the repo (`app.core.triggers`), the text
after the phrase is the proposal of the card, the label comes from the code,
and nothing is stored before the person answers "Speichern". The planner is
never asked.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from unit.test_memory_capture import Setup

from app.core.memory import PERSONAL, SOURCE
from app.core.memory_capture import CARD_PROPOSED, CARD_SAVED
from app.core.turn import PlannerStep, Proposal
from app.services.core_worker import Runtime

X = "Kunde Z will vormittags angerufen werden"


@pytest.mark.req("FA-51", "FA-24")
def test_merk_dir_without_a_tool_call_gives_the_card_and_stores_nothing() -> None:
    s = Setup()
    texts = s.say(f"Merk dir: {X}")
    assert s.cards() == [(CARD_PROPOSED, X)]
    assert s.memory() == [] and s.audit == []
    [card] = texts
    assert "Merken? „" in card and "Gilt: Nur für Sie" in card
    # Recognised by the code alone: the model is not asked.
    assert s.planner.requests == []
    # Another message drops the card: still nothing stored, also not by a late answer.
    s.say("Wie spät ist es?")
    s.say("Speichern")
    assert s.memory() == [] and s.audit == []


@pytest.mark.req("FA-51", "FA-24")
def test_confirming_the_card_stores_exactly_one_entry_with_one_audit_row() -> None:
    s = Setup()
    s.say(f"Vera, merk dir: {X}")
    s.clock.now += 3
    s.say("Speichern")
    [(_, e)] = s.memory()
    assert e.content == X and e.owner == "anna" and e.label == PERSONAL
    assert e.confirmed and not e.derived and e.origin_message == "k1"
    assert s.cards() == [(CARD_SAVED, X)]
    assert s.ops() == [("memory_create", "write")]
    assert X not in json.dumps(s.audit, ensure_ascii=False)
    # Saying it again stores nothing more.
    s.say("Speichern")
    assert len(s.memory()) == 1 and len(s.audit) == 1


@pytest.mark.req("FA-51")
def test_discarding_the_card_of_a_fixed_phrase_stores_nothing() -> None:
    s = Setup()
    s.say(f"Merke dir, dass {X}.")
    [text] = s.say("Verwerfen")
    assert s.memory() == [] and s.audit == []
    assert "nichts gespeichert" in text.lower()


@pytest.mark.req("FA-50", "AR-04")
def test_the_label_of_the_card_comes_from_the_code_after_a_shown_source() -> None:
    read = PlannerStep(None, (Proposal("mail_read", {"message_id": "d-a"}),))
    s = Setup(read)
    s.say("Zeig mir D-a")
    [card] = s.say("Merk dir: Frist beim Rahmenvertrag prüfen.")
    assert "Nur solange Sie die Quelle sehen dürfen" in card
    s.say("Speichern")
    [(_, e)] = s.memory()
    assert e.label == SOURCE and [r.resource_id for r in e.source_refs] == ["d-a"]


@pytest.mark.req("FA-53")
@pytest.mark.parametrize(
    ("text", "flag"),
    [
        ("Merk dir: Ich habe Diabetes.", False),  # fixed list
        ("Merk dir: Ich gehe Donnerstag zur Kur.", True),  # second check
        ("Merk dir: Ben mag keinen Kaffee.", False),  # another person
    ],
)
def test_the_checks_of_every_entry_keep_the_card_back(text: str, flag: bool) -> None:
    s = Setup(flag=flag)
    [said] = s.say(text)
    assert s.cards() == [] and s.memory() == []
    s.say("Speichern")
    assert s.memory() == [] and s.audit == []
    assert said


@pytest.mark.req("FA-51", "FA-52")
def test_with_memory_off_the_fixed_phrase_gives_no_card() -> None:
    s = Setup()
    asyncio.run(s.shared.save_settings("anna", {"learning_mode": "off"}))
    [said] = s.say(f"Merk dir: {X}")
    assert s.cards() == [] and s.memory() == []
    assert "Ihr Gedächtnis ist ausgeschaltet." in said


@pytest.mark.req("FA-54")
def test_in_a_group_room_the_fixed_phrase_stores_nothing_and_shows_no_card() -> None:
    s = Setup()
    s.say(f"Vera, merk dir: {X}", group=True)
    assert s.cards() == [] and s.memory() == []


@pytest.mark.req("FA-51")
def test_the_core_has_no_path_that_stores_without_a_card() -> None:
    # The old immediate store of the fixed phrase is gone (ASS-47-A1).
    assert not hasattr(Runtime, "remember")
