"""Reminders on an occasion in the archive (F-ASS-13, d&a 2.8; ASS-15).

The archive here is a stand-in that answers each person with what that person
may read, as the tool server of the archive does with the person's token. Its
log of calls is the access log of the tool server (ASS-15-A5). The store is
the one of a single process; `tests/live/test_reminders_live.py` proves the
same rows on assist-db.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.channels.web import MemoryWebChat
from app.core import occasions as occ
from app.core import reminders as rem
from app.core.occasions import Condition, Event, Occasion, OccasionCard, OccasionHeldError
from app.core.reminders import Job, MemoryReminders, Question, ReminderError

BERLIN = ZoneInfo("Europe/Berlin")
START = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
ARCHIVE = "mcp-paperless"
NAMES = {
    "correspondent": {17: "Lieferant Y", 18: "Stadtwerke"},
    "document_type": {4: "Rechnung"},
    "tag": {9: "S"},
}
CHECK = timedelta(seconds=occ.CHECK_S)


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


async def _free(owner: str) -> bool:
    return False


@dataclass
class Doc:
    id: int
    correspondent: int
    added: datetime
    readers: frozenset[str]
    document_type: int | None = None
    tags: tuple[int, ...] = ()
    modified: datetime | None = None


@dataclass
class Archive:
    """The archive's tool server as each person sees it with her own token."""

    docs: list[Doc] = field(default_factory=list)
    delegated: set[str] = field(default_factory=lambda: {"anna", "ben"})
    calls: list[tuple[str, str]] = field(default_factory=list)

    def _held(self, person: str) -> None:
        if person not in self.delegated:
            raise OccasionHeldError

    async def search(self, person: str, occasion: Occasion) -> list[Event]:
        self._held(person)
        self.calls.append((person, "search_documents"))
        c = occasion.condition
        return [
            Event(ARCHIVE, str(d.id), d.added, (d.modified or d.added).isoformat())
            for d in self.docs
            if person in d.readers
            and d.correspondent == c.correspondent_id
            and c.document_type_id in (None, d.document_type)
            and (c.tag_id is None or c.tag_id in d.tags)
            and d.added > occasion.watermark
        ]

    async def visible(self, person: str, event: Event) -> bool:
        self._held(person)
        self.calls.append((person, "get_document_metadata"))
        return any(str(d.id) == event.resource_id and person in d.readers for d in self.docs)


class World:
    def __init__(self) -> None:
        self.store = MemoryReminders()
        self.chat = MemoryWebChat()
        self.archive = Archive()
        self.held: list[str] = []

    def create(self, owner: str = "anna", mode: str = "einmalig", **cond: Any) -> str:
        condition = {"correspondent_id": 17, "tag_id": 9, **cond}
        card = occ.propose("Rechnung prüfen", condition, mode, NAMES, catalog_id=ARCHIVE, lang="de")
        assert isinstance(card, OccasionCard), card
        saved = _run(occ.create(self.store, owner, card, now=START, zone=BERLIN))
        return saved.id

    def tick(self, at: datetime) -> int:
        async def send(job: Job) -> bool:
            if job.kind == occ.KIND:
                outcome = await occ.check(
                    self.store,
                    self.archive,
                    self.chat,
                    job,
                    now=at,
                    stopped=_free,
                    held_for=self.held.append,
                )
            else:
                outcome = await rem.deliver(self.store, self.chat, job, now=at, stopped=_free)
            return outcome != "early"

        return _run(self.store.fire_due(at, send))

    def ticks(self, n: int) -> None:
        for i in range(1, n + 1):
            self.tick(START + i * CHECK)

    def lines(self, owner: str = "anna") -> list[str]:
        return [ln.text for ln in _run(self.chat.lines(owner))]


# --- the condition as a sentence (UXA-B11) ------------------------------------------


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    "condition",
    [
        Condition(17),
        Condition(17, document_type_id=4),
        Condition(17, tag_id=9),
        Condition(17, document_type_id=4, tag_id=9),
    ],
)
def test_sentence_and_structure_round_trip(condition: Condition) -> None:
    for lang in ("de", "en"):
        sentence = occ.render_condition(condition, NAMES, lang)
        assert occ.read_condition(sentence, NAMES, lang) == condition


@pytest.mark.req("FA-61")
def test_the_card_shows_the_checked_condition_before_saving() -> None:
    card = occ.propose(
        "Rechnung prüfen",
        {"correspondent_id": 17, "document_type_id": 4},
        "einmalig",
        NAMES,
        catalog_id=ARCHIVE,
        lang="de",
    )
    assert isinstance(card, OccasionCard)
    shown = card.as_dict("de")
    assert shown["condition"] == (
        "Wenn im Archiv ein Dokument von Lieferant Y der Art Rechnung eingeht"
    )
    assert shown["check"] == "Geprüft wird etwa alle 5 Minuten."
    assert shown["mode"] == "einmalig" and shown["channel"] == "Chat"
    assert "id" not in shown


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    ("condition", "code"),
    [
        ({}, "ASSIST-OCCASION-CONDITION"),
        ({"correspondent_id": "17"}, "ASSIST-OCCASION-CONDITION"),
        ({"correspondent_id": True}, "ASSIST-OCCASION-CONDITION"),
        ({"correspondent_id": 0}, "ASSIST-OCCASION-CONDITION"),
        ({"correspondent_id": 17, "query": "x"}, "ASSIST-OCCASION-CONDITION"),
        ({"correspondent_id": 99}, "ASSIST-OCCASION-UNKNOWN"),
        ({"correspondent_id": 17, "tag_id": 5}, "ASSIST-OCCASION-UNKNOWN"),
    ],
)
def test_a_condition_outside_the_persons_view_or_shape_stores_nothing(
    condition: dict[str, Any], code: str
) -> None:
    card = occ.propose("x", condition, "einmalig", NAMES, catalog_id=ARCHIVE, lang="de")
    assert card == Question(code)


@pytest.mark.req("FA-61")
def test_mode_and_text_are_checked() -> None:
    cond = {"correspondent_id": 17}
    assert occ.propose("x", cond, "immer", NAMES, catalog_id=ARCHIVE, lang="de") == Question(
        "ASSIST-OCCASION-MODE"
    )
    assert occ.propose(" ", cond, "einmalig", NAMES, catalog_id=ARCHIVE, lang="de") == Question(
        "ASSIST-REMINDER-TEXT"
    )


# --- ASS-15-A1: a readable document gives exactly one reminder ------------------------


@pytest.mark.req("FA-61")
def test_a_readable_document_gives_one_reminder_with_its_reference_within_two_checks() -> None:
    w = World()
    rid = w.create()
    w.archive.docs.append(Doc(42, 17, START + timedelta(minutes=2), frozenset({"anna"}), tags=(9,)))
    w.ticks(2)
    lines = w.lines()
    assert len(lines) == 1
    assert lines[0].startswith("Erinnerung: Rechnung prüfen")
    assert "Dokument 42" in lines[0]
    r = _run(w.store.get("anna", rid))
    assert r is not None and r.trigger == "anlass" and r.state == "zugestellt"
    w.ticks(4)
    assert len(w.lines()) == 1


# --- ASS-15-A2: an event for an invisible source is not delivered ---------------------


@pytest.mark.req("FA-61")
def test_a_document_only_ben_may_read_gives_anna_nothing_after_three_checks() -> None:
    w = World()
    rid = w.create()
    w.archive.docs.append(Doc(43, 17, START + timedelta(minutes=1), frozenset({"ben"}), tags=(9,)))
    w.ticks(3)
    assert w.lines() == []
    r = _run(w.store.get("anna", rid))
    assert r is not None and r.state == "geplant"
    assert _run(w.store.seen_resource("anna", rid, "43")) is False
    # Every call to the archive was anna's own.
    assert {p for p, _ in w.archive.calls} == {"anna"}


@pytest.mark.req("FA-61")
def test_an_event_whose_source_is_no_longer_visible_at_delivery_is_not_delivered() -> None:
    w = World()
    rid = w.create()
    w.archive.docs.append(Doc(44, 17, START + timedelta(minutes=1), frozenset({"anna"}), tags=(9,)))

    async def gone(person: str, event: Event) -> bool:
        return False

    w.archive.visible = gone  # type: ignore[method-assign]
    w.ticks(3)
    assert w.lines() == []
    assert _run(w.store.seen_resource("anna", rid, "44")) is False


# --- ASS-15-A3: at most one per document -------------------------------------------


@pytest.mark.req("FA-61")
def test_a_document_changed_twice_gives_no_second_reminder_for_a_one_time_rule() -> None:
    w = World()
    w.create()
    doc = Doc(45, 17, START + timedelta(minutes=1), frozenset({"anna"}), tags=(9,))
    w.archive.docs.append(doc)
    w.ticks(1)
    for minutes in (7, 12):
        doc.modified = START + timedelta(minutes=minutes)
        w.ticks(3)
    assert len(w.lines()) == 1


@pytest.mark.req("FA-61")
def test_a_recurring_rule_reminds_once_per_document() -> None:
    w = World()
    rid = w.create(mode="wiederkehrend")
    first = Doc(46, 17, START + timedelta(minutes=1), frozenset({"anna"}), tags=(9,))
    w.archive.docs.append(first)
    w.ticks(1)
    first.modified = START + timedelta(minutes=6)
    # A change that moves the document's entry again does not remind twice.
    first.added = START + timedelta(minutes=6)
    w.archive.docs.append(Doc(47, 17, START + timedelta(minutes=7), frozenset({"anna"}), tags=(9,)))
    w.ticks(3)
    lines = w.lines()
    assert len(lines) == 2  # noqa: PLR2004
    assert "Dokument 46" in lines[0] and "Dokument 47" in lines[1]
    r = _run(w.store.get("anna", rid))
    assert r is not None and r.state == "geplant"


# --- ASS-15-A5: a withdrawn authorisation holds the rule ------------------------------


@pytest.mark.req("FA-61")
def test_a_withdrawn_authorisation_holds_the_rule_with_exactly_one_notice() -> None:
    w = World()
    rid = w.create()
    w.archive.delegated.discard("anna")
    w.ticks(2)
    r = _run(w.store.get("anna", rid))
    assert r is not None and r.state == "angehalten"
    lines = w.lines()
    assert len(lines) == 1 and "angehalten" in lines[0]
    assert w.held == ["anna"]
    # No call to the archive at all, and none with another identity.
    assert w.archive.calls == []
    w.ticks(4)
    assert len(w.lines()) == 1
    assert rem.view(r, "de")["actions"] == ["cancel"]


# --- the rule is not a time reminder ------------------------------------------------


@pytest.mark.req("FA-61")
def test_an_occasion_rule_can_be_cancelled_but_not_moved() -> None:
    w = World()
    rid = w.create()
    r = _run(w.store.get("anna", rid))
    assert r is not None
    assert rem.view(r, "de")["actions"] == ["cancel"]
    with pytest.raises(ReminderError) as exc:
        _run(
            rem.act(
                w.store, "anna", rid, "postpone", version=r.version, now=START, when="morgen um 9"
            )
        )
    assert exc.value.code == "ASSIST-REMINDER-NOT-NOW"
    _run(rem.act(w.store, "anna", rid, "cancel", version=r.version, now=START))
    w.archive.docs.append(Doc(48, 17, START + timedelta(minutes=1), frozenset({"anna"}), tags=(9,)))
    w.ticks(3)
    assert w.lines() == []
    assert w.archive.calls == []


@pytest.mark.req("FA-61")
def test_erasing_the_person_takes_the_rule_and_what_was_seen() -> None:
    w = World()
    rid = w.create()
    w.archive.docs.append(Doc(49, 17, START + timedelta(minutes=1), frozenset({"anna"}), tags=(9,)))
    w.ticks(1)
    assert _run(w.store.seen_resource("anna", rid, "49")) is True
    assert _run(w.store.erase("anna")) == 1
    assert _run(w.store.seen_resource("anna", rid, "49")) is False


@pytest.mark.req("FA-61")
def test_the_stored_occasion_names_operation_mode_and_watermark_only() -> None:
    o = Occasion(ARCHIVE, Condition(17, tag_id=9), "einmalig", START)
    stored = o.as_dict()
    assert stored == {
        "integration": ARCHIVE,
        "operation": "search_documents",
        "condition": {"correspondent_id": 17, "document_type_id": None, "tag_id": 9},
        "mode": "einmalig",
        "watermark": "2026-11-20T08:00:00Z",
    }
    assert occ.parse_occasion(stored) == o
    with pytest.raises(ReminderError):
        occ.parse_occasion({**stored, "operation": "delete_document"})
