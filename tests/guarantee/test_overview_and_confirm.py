"""Overview from the person's own sources (FA-60, FA-11), events (FA-19), confirmation (SE-26)."""

from __future__ import annotations

import pytest

from app.core.attention import Event
from app.core.confirm import PendingQuestions
from app.core.content import DataClass
from app.core.events import events_from_reader
from app.core.gate import Outcome
from app.core.overview import Item, OverviewSetting, build_overview, schedule_request
from app.core.reader import ReaderRejectedError, accept
from app.core.trust import Trust


@pytest.mark.req("FA-60")
def test_overview_only_from_the_persons_sources() -> None:
    items = [
        Item("anna", "mail", "Angebot Lieferant"),
        Item("ben", "mail", "Gehaltsabrechnung Ben"),
        Item("anna", "calendar", "10:00 Jour fixe"),
        Item("team:vertrieb", "mail", "Teampostfach"),
    ]
    ov = build_overview("anna", items, moved=[])
    assert [i.text for i in ov.items] == ["Angebot Lieferant", "10:00 Jour fixe"]


@pytest.mark.req("FA-11")
def test_overview_names_everything_moved_with_the_way_back() -> None:
    ov = build_overview("anna", [], moved=[("m1", "INBOX", "Newsletter")])
    assert ov.moved == [{"message": "m1", "to": "Newsletter", "back_to": "INBOX"}]


@pytest.mark.req("FA-60", "FA-61")
def test_time_and_channel_are_settings_and_timing_goes_to_the_flow_schedule() -> None:
    s = OverviewSetting(
        person="anna", kind="morning", at="07:30", channel="matrix", zone="Europe/Berlin"
    )
    req = schedule_request(s)
    assert req == {
        "provider": "schedule",
        "cron": "30 7 * * 1-5",
        "timezone": "Europe/Berlin",
        "workflow": "assist.overview.morning",
        "input": {"person": "anna", "channel": "matrix"},
    }
    weekly = schedule_request(OverviewSetting("anna", "week", "16:00", "web", "Europe/Berlin"))
    assert weekly["cron"] == "0 16 * * 5"
    with pytest.raises(ValueError):
        OverviewSetting("anna", "morning", "25:00", "matrix", "Europe/Berlin")


@pytest.mark.req("FA-19")
@pytest.mark.sector("N-12")
def test_events_are_typed_extracts_with_a_reference_set_by_code() -> None:
    r = accept(
        "extract_events",
        {
            "events": [
                {"kind": "deadline", "when": "2026-11-20", "what": "Angebot abgeben"},
                {"kind": "commitment_given", "when": "2026-11-19"},
            ]
        },
    )
    evs = events_from_reader(
        r, ref="mail:42", sender="x@kunde.example", data_class=DataClass.INTERNAL
    )
    assert [(e.kind, e.ref) for e in evs] == [
        ("deadline", "mail:42"),
        ("commitment_given", "mail:42"),
    ]
    assert all(isinstance(e, Event) for e in evs)


@pytest.mark.req("FA-19")
def test_the_reader_cannot_set_the_reference() -> None:
    with pytest.raises(ReaderRejectedError):
        accept(
            "extract_events",
            {"events": [{"kind": "deadline", "when": "2026-11-20", "ref": "mail:other"}]},
        )


@pytest.mark.req("SE-26")
def test_yes_executes_exactly_the_shown_values() -> None:
    q = PendingQuestions()
    qid = q.ask(
        "anna",
        action="calendar.create_own",
        values={"title": "Zahnarzt", "start": "2026-11-20T10:00+01:00", "minutes": 30},
    )
    out = q.answer("anna", qid, "Ja", trust=Trust.MEDIUM)
    assert out.outcome is Outcome.EXECUTE
    assert out.values == {"title": "Zahnarzt", "start": "2026-11-20T10:00+01:00", "minutes": 30}
    with pytest.raises(KeyError):
        q.answer("anna", qid, "Ja", trust=Trust.MEDIUM)  # used once


@pytest.mark.req("SE-26")
def test_the_same_instruction_by_mail_gives_only_a_draft() -> None:
    q = PendingQuestions()
    qid = q.ask("anna", action="calendar.create_own", values={"title": "X"})
    assert q.answer("anna", qid, "Ja", trust=Trust.LOW).outcome is Outcome.DRAFT


@pytest.mark.req("SE-26")
def test_answer_with_other_values_or_from_another_person_does_not_execute() -> None:
    q = PendingQuestions()
    qid = q.ask("anna", action="calendar.create_own", values={"title": "X"})
    assert q.answer("anna", qid, "Ja, aber um 11 Uhr", trust=Trust.HIGH).outcome is (
        Outcome.PROPOSE
    )
    qid2 = q.ask("anna", action="calendar.create_own", values={"title": "X"})
    with pytest.raises(PermissionError):
        q.answer("ben", qid2, "Ja", trust=Trust.HIGH)
