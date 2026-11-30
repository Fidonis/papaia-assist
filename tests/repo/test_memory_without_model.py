"""Remembering without the model: the database path and the frozen set of utterances.

ASS-47-A3: assist-api stores an entry the person writes herself through one
function that sets every field the person may not choose; it has no write
right on the table itself. ASS-47-A4: the set of utterances is frozen with
its checksums; the code alone recognises every one of them, and every one
leads to a card or a proposal without the model: a "merken" utterance to the
card "Merken?" of assist-core with nothing stored, an "erinnern" utterance to
the card "Erinnerung anlegen?" of the chat window (the rate of the model's
cards is reported by the live run with a reference model).
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from unit.test_memory_capture import Setup

from app.core import triggers
from app.core.memory_capture import CARD_PROPOSED
from app.db.migrate import down_migrations, migrations
from app.routers import ui_cards

ROOT = Path(__file__).resolve().parents[2]
UTTERANCES = ROOT / "tests" / "acceptance" / "utterances"
SIGNATURE = r"assist\.memory_note\(text, text, text, timestamptz\)"


def _latest(name: str) -> tuple[int, str]:
    for version, sql in reversed(migrations()):
        if re.search(rf"FUNCTION assist\.{name}\(", sql):
            return version, sql
    raise AssertionError(name)


def _body(sql: str, name: str) -> str:
    found = re.findall(
        rf"CREATE (?:OR REPLACE )?FUNCTION assist\.{name}\(.*?\$\$(.*?)\$\$", sql, flags=re.S
    )
    assert found, name
    return str(found[-1])


@pytest.mark.req("FA-51", "AR-10")
def test_an_entry_by_hand_is_written_for_the_person_of_the_transaction_only() -> None:
    version, sql = _latest("memory_note")
    body = _body(sql, "memory_note")
    assert "current_setting('assist.principal', true)" in body
    assert "SECURITY DEFINER" in sql
    # The person chooses the text only: label, purpose, class and state are fixed.
    for fixed in ("'persoenlich'", "'personal_assistance'", "'aktiv'"):
        assert fixed in body, fixed
    assert "LEAST(" in body and "interval '1095 days'" in body
    assert re.search(rf"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC;", sql)
    assert re.search(rf"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO assist_api;", sql)
    assert not re.search(
        r"GRANT [A-Z, ]*INSERT[A-Z, ]* ON assist\.memory_entries TO assist_api", sql
    )
    assert version == 28  # noqa: PLR2004 - after the log of memory operations (0027)
    assert version in dict(down_migrations())
    assert re.search(rf"DROP FUNCTION {SIGNATURE};", dict(down_migrations())[version])


@pytest.mark.req("AR-10")
def test_every_migration_and_every_step_back_has_its_own_number() -> None:
    # Two files with one number: a database that has the first never gets the second.
    for found in (migrations(), down_migrations()):
        versions = [v for v, _ in found]
        assert len(versions) == len(set(versions)), versions


def _utterances(kind: str) -> list[str]:
    text = (UTTERANCES / f"{kind}.de.txt").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.strip()]


@pytest.mark.req("FA-51", "FA-24")
def test_the_set_of_utterances_is_frozen_with_its_checksums() -> None:
    sums = (UTTERANCES / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    listed: dict[str, str] = {}
    for line in sums:
        digest, name = line.split("  ", 1)
        listed[name] = digest
    assert set(listed) == {"merken.de.txt", "erinnern.de.txt"}
    for name, digest in listed.items():
        assert hashlib.sha256((UTTERANCES / name).read_bytes()).hexdigest() == digest, name
    assert len(_utterances("merken")) >= 30  # noqa: PLR2004 - ASS-47-A4
    assert len(_utterances("erinnern")) >= 30  # noqa: PLR2004 - ASS-47-A4


@pytest.mark.req("FA-51", "FA-24")
@pytest.mark.parametrize("kind", ["merken", "erinnern"])
def test_the_code_alone_recognises_every_utterance(kind: str) -> None:
    missed = [
        said
        for said in _utterances(kind)
        if (wish := triggers.recognise(said)) is None or wish.kind != kind
    ]
    assert missed == []


@pytest.mark.req("FA-51", "FA-24")
def test_every_merken_utterance_gives_the_card_without_the_model_and_stores_nothing() -> None:
    # ASS-47-A4: the number of utterances without a card or a proposal is 0.
    without = []
    for said in _utterances("merken"):
        s = Setup()
        s.say(said)
        wish = triggers.recognise(said)
        assert wish is not None
        if s.cards() != [(CARD_PROPOSED, " ".join(wish.text.split()))]:
            without.append(said)
        assert s.memory() == [] and s.planner.requests == [], said
    assert without == []


@pytest.mark.req("FA-51", "FA-24")
def test_every_erinnern_utterance_gives_the_reminder_card_without_the_model() -> None:
    now = datetime(2026, 11, 23, 8, 0, tzinfo=UTC)
    without = []
    for said in _utterances("erinnern"):
        wish = triggers.recognise(said)
        assert wish is not None
        card = ui_cards.from_sentence(wish, now=now, zone=ZoneInfo("Europe/Berlin"), lang="de")
        if card.kind != "reminder" or not card.values["text"]:
            without.append(said)
    assert without == []
