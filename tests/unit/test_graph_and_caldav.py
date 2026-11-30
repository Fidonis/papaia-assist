"""Graph mailbox and calendars against stand-ins (FA-11, FA-20, DS-04)."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from standins.graph import GraphState

from app.connectors.caldav_calendar import busy_from_ics
from app.connectors.graph import GraphCalendar, GraphMailbox
from app.core.own_area import OwnArea, OwnAreaError, Step


def graph() -> tuple[GraphState, httpx.Client]:
    s = GraphState()
    s.add_folder("Projekte")
    for i in range(3):
        s.add_message(f"m{i}")
    client = httpx.Client(
        transport=httpx.MockTransport(s.handler),
        base_url="https://graph.stand-in.example/v1.0",
        headers={"Authorization": f"Bearer {s.token}"},
    )
    return s, client


@pytest.mark.req("FA-11")
def test_graph_mailbox_flags_categories_moves_drafts_and_undo() -> None:
    s, client = graph()
    box = GraphMailbox(client)
    state = box.snapshot()
    assert set(state.messages) == {"m0", "m1", "m2"}
    assert state.special_use["Gelöschte Elemente"] == "\\Trash"
    area = OwnArea(state, designated={"Projekte", "Gelöschte Elemente"}, effect=box)
    area.apply(Step("flag", "m0"), origin="mail:m0")
    area.apply(Step("category", "m1", value="Rechnung"), origin="person")
    area.apply(Step("move", "m2", folder="Projekte"), origin="person")
    area.apply(Step("draft", "m0", value="d-1"), origin="person")
    with pytest.raises(OwnAreaError):
        area.apply(Step("move", "m1", folder="Gelöschte Elemente"), origin="person")
    assert s.messages["m0"]["flag"]["flagStatus"] == "flagged"
    assert s.messages["m1"]["categories"] == ["Rechnung"]
    assert s.messages["m2"]["parentFolderId"] == "id-projekte"
    assert any(m["isDraft"] for m in s.messages.values())
    assert not [c for c in s.calls if c[0] == "DELETE"]
    area.undo_since(0.0 if not area.journal else area.journal[0].at - 1)
    assert s.messages["m2"]["parentFolderId"] == "id-inbox"
    assert s.messages["m1"]["categories"] == []
    assert s.messages["m0"]["flag"]["flagStatus"] == "notFlagged"
    assert not any(m["isDraft"] for m in s.messages.values())


@pytest.mark.req("FA-20", "DS-04")
def test_graph_calendar_reads_private_events_only_as_busy() -> None:
    s, client = graph()
    s.events = [
        {
            "subject": "Arzttermin",
            "sensitivity": "private",
            "showAs": "busy",
            "start": {"dateTime": "2026-11-20T09:00:00.0000000", "timeZone": "UTC"},
            "end": {"dateTime": "2026-11-20T10:00:00.0000000", "timeZone": "UTC"},
            "categories": [],
        },
        {
            "subject": "Jour fixe",
            "sensitivity": "normal",
            "showAs": "busy",
            "start": {"dateTime": "2026-11-20T11:00:00.0000000", "timeZone": "UTC"},
            "end": {"dateTime": "2026-11-20T12:00:00.0000000", "timeZone": "UTC"},
            "categories": ["Privat"],
        },
        {
            "subject": "Messe",
            "sensitivity": "normal",
            "showAs": "busy",
            "start": {"dateTime": "2026-11-20T13:00:00.0000000", "timeZone": "UTC"},
            "end": {"dateTime": "2026-11-20T14:00:00.0000000", "timeZone": "UTC"},
            "categories": [],
        },
    ]
    cal = GraphCalendar(client, excluded_categories={"Privat"})
    entries = cal.entries(datetime(2026, 11, 20, tzinfo=UTC), datetime(2026, 11, 21, tzinfo=UTC))
    assert [(e.title, e.busy_only) for e in entries] == [
        (None, True),
        (None, True),
        ("Messe", False),
    ]
    assert "Arzttermin" not in repr(entries)


ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:1
SUMMARY:Zahnarzt
CLASS:PRIVATE
DTSTART;TZID=Europe/Berlin:20261120T090000
DTEND;TZID=Europe/Berlin:20261120T100000
END:VEVENT
BEGIN:VEVENT
UID:2
SUMMARY:Kunden
 termin
DTSTART:20261120T130000Z
DTEND:20261120T140000Z
END:VEVENT
END:VCALENDAR
"""


@pytest.mark.req("FA-20", "DS-04")
def test_caldav_events_are_parsed_with_zone_and_private_ones_are_busy_only() -> None:
    entries = busy_from_ics(ICS, excluded_categories=set())
    assert [(e.title, e.busy_only, e.start.isoformat()) for e in entries] == [
        (None, True, "2026-11-20T08:00:00+00:00"),
        ("Kundentermin", False, "2026-11-20T13:00:00+00:00"),
    ]
