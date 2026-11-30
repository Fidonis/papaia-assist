"""Room reminders read from assist-db give their ids in the one form the page uses (ADR 0058).

The column is a uuid: asyncpg returns `uuid.UUID`, the definer function JSON
gives the canonical text with dashes. Both come out as 32 hex characters, the
form the page's forms and the routes use.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.db.room_extras import _due_of, _reminder

DUE = datetime(2026, 11, 23, 11, 0, tzinfo=UTC)


def test_a_reminder_row_gives_its_id_as_32_hex() -> None:
    rid = uuid.uuid4()
    row = {
        "id": rid,
        "room": "a" * 32,
        "body": "Abnahme",
        "refs": "[]",
        "due_at": DUE,
        "tz": "Europe/Berlin",
        "state": "geplant",
        "created_by": "anna",
        "changed_by": "",
        "changed_at": None,
    }
    assert _reminder(row).id == rid.hex


def test_a_due_job_gives_the_reminder_id_as_32_hex() -> None:
    rid = uuid.uuid4()
    job = uuid.uuid4().hex
    d = {
        "kind": "room_due",
        "person": "",
        "id": str(rid),
        "room": "a" * 32,
        "body": "Abnahme",
        "refs": [],
        "due_at": int(DUE.timestamp()),
        "tz": "Europe/Berlin",
        "state": "geplant",
        "created_by": "anna",
        "room_name": "Projekt Nord",
        "members": ["anna", "ben"],
    }
    due = _due_of(d, job)
    assert (due.reminder.id, due.members, due.job_id) == (rid.hex, frozenset({"anna", "ben"}), job)
