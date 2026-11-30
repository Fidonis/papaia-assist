"""List, change, postpone and cancel reminders over assist-api (ASS-18, ASS-20; d&a 2.7).

Two ways in: the REST surface of the conversation's cards (`/api/v1/me/reminders`)
and the collection `reminders` of the personal area (Me v2, `update`, `end`,
`renew`). Both work on the one store, so a change in the personal area is what
the conversation lists next, and the due service delivers at the new time.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from papaia_kit.conformance.me_v2 import load_me_declaration

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core import due_event
from app.core import reminders as rem
from app.core.reminders import Job, Listing, MemoryReminders
from app.services.main import reminder_settings

from .asgi import Client
from .test_me_v2 import MANIFEST

SECRET = b"t" * 32
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)  # 15:00 in Berlin
BERLIN = ZoneInfo("Europe/Berlin")
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"}), azp="papaia-me"),
    "t-ben": Caller("ben", frozenset({"assist-member"}), azp="papaia-me"),
    "t-admin": Caller("root", frozenset({"assist-admin"}), azp="assist-web"),
}
ANNA = {"Authorization": "Bearer t-anna"}
BEN = {"Authorization": "Bearer t-ben"}
V1 = "/api/v1/me/reminders"
ITEMS = "/api/v2/me/reminders/items"


class Clock:
    def __init__(self) -> None:
        self.at = FRIDAY

    def __call__(self) -> datetime:
        return self.at


def _client(**kw: Any) -> tuple[Client, Installation, Clock, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    clock = Clock()
    s = Installation(
        chat=MemoryWebChat(),
        reminders=MemoryReminders(),
        due_secret=SECRET,
        clock=clock,
        audit=AuditLog(emit=rows.append),
        **kw,
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, clock, rows


def _key() -> str:
    return uuid.uuid4().hex


def _create(c: Client, text: str, when: str, who: dict[str, str] = ANNA) -> str:
    r = c.post(V1, headers={**who, "Idempotency-Key": _key()}, json={"text": text, "when": when})
    assert r.status_code == 201, r.text
    rid: str = r.json()["card"]["id"]
    return rid


def _act(c: Client, rid: str, action: str, body: dict[str, Any], who: dict[str, str] = ANNA) -> Any:
    return c.post(
        f"{V1}/{rid}/{action}",
        headers={**who, "Idempotency-Key": _key(), "Accept-Language": "de"},
        json=body,
    )


def _tick(c: Client, s: Installation, at: datetime) -> None:
    """One round of the due service: every due job as a signed event to assist-api."""
    jobs: list[Job] = []

    async def keep(job: Job) -> bool:
        jobs.append(job)
        return False

    store, clock = s.reminders, s.clock
    assert isinstance(store, MemoryReminders)
    assert isinstance(clock, Clock)
    clock.at = at
    asyncio.run(store.fire_due(at, keep))
    for job in jobs:
        body = due_event.encode(job)
        headers = due_event.sign(SECRET, body, now=at.timestamp(), webhook_id=_key())
        r = c.post(due_event.PATH, content=body, headers=headers)
        assert r.status_code in {200, 425}, r.text


def _lines(s: Installation, person: str = "anna") -> list[str]:
    return [ln.text for ln in asyncio.run(s.chat.lines(person))]


def _items(c: Client, who: dict[str, str] = ANNA) -> list[dict[str, Any]]:
    r = c.get(ITEMS, headers=who)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    found: list[dict[str, Any]] = r.json()["items"]
    return found


def _me(c: Client, rid: str, operation: str, etag: str, body: dict[str, Any] | None = None) -> Any:
    return c.post(
        f"{ITEMS}/{rid}/{operation}",
        headers={**ANNA, "Idempotency-Key": _key(), "If-Match": etag},
        json=body if body is not None else {},
    )


# --- the REST surface of the cards -------------------------------------------------


@pytest.mark.req("FA-61", "SE-52")
def test_the_list_shows_every_reminder_of_the_person_with_its_state_and_actions() -> None:
    c, s, _, _ = _client()
    _create(c, "Rechnung zahlen", "heute um 15:30")
    _create(c, "Blumen gießen", "morgen um neun")
    _create(c, "Bens Sache", "morgen um neun", who=BEN)
    _tick(c, s, datetime(2026, 11, 20, 14, 31, tzinfo=UTC))
    r = c.get(V1, headers={**ANNA, "Accept-Language": "de"})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    listed = r.json()["reminders"]
    assert [x["text"] for x in listed] == ["Rechnung zahlen", "Blumen gießen"]
    assert listed[0]["state"] == "zugestellt"
    assert listed[0]["delivered"]["channel"] == "chat"
    assert listed[1]["state"] == "geplant"
    assert listed[1]["actions"] == ["change", "cancel"]
    assert listed[1]["version"] == 1


@pytest.mark.req("FA-61", "SE-52")
def test_change_cancel_and_restore_each_write_one_audit_row_without_the_text() -> None:
    c, s, _, rows = _client()
    rid = _create(c, "Blumen gießen", "morgen um neun")
    rows.clear()
    r = _act(c, rid, "change", {"version": 1, "when": "morgen um 11"})
    assert r.status_code == 200, r.text
    assert r.json()["reminder"]["due_at"] == "2026-11-21T10:00:00Z"
    assert r.json()["reminder"]["version"] == 2  # noqa: PLR2004
    assert _act(c, rid, "cancel", {"version": 2}).json()["reminder"]["state"] == "abgesagt"
    assert _act(c, rid, "restore", {"version": 3}).json()["reminder"]["state"] == "geplant"
    assert [row["operation"] for row in rows] == [
        "reminder_change",
        "reminder_cancel",
        "reminder_restore",
    ]
    for row in rows:
        assert row["sub"] == "anna"
        assert row["effect"] == "write"
        assert row["object_ref"] == {"type": "reminder", "id": rid}
        assert row["correlation_id"]
        assert "Blumen" not in str(row)


@pytest.mark.req("FA-61")
def test_a_stale_version_a_wrong_state_and_a_foreign_reminder_are_refused() -> None:
    c, s, _, rows = _client()
    rid = _create(c, "Blumen gießen", "morgen um neun")
    rows.clear()
    assert _act(c, rid, "change", {"version": 7, "when": "morgen um 11"}).status_code == 412  # noqa: PLR2004
    assert _act(c, rid, "snooze", {"version": 1}).status_code == 409  # noqa: PLR2004
    foreign = _act(c, rid, "cancel", {"version": 1}, who=BEN)
    assert foreign.status_code == 404  # noqa: PLR2004
    assert _act(c, uuid.uuid4().hex, "cancel", {"version": 1}).status_code == 404  # noqa: PLR2004
    assert _act(c, rid, "explode", {"version": 1}).status_code == 404  # noqa: PLR2004
    assert _act(c, "../x", "cancel", {"version": 1}).status_code == 404  # noqa: PLR2004
    assert rows == []
    assert asyncio.run(s.reminders.listing("anna"))[0].state == "geplant"


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"version": "1"},
        {"version": 1, "owner": "ben"},
        {"version": 1, "when": "x" * 201},
        {"version": 1, "text": "x" * 501},
        {"version": 1, "due_at": "morgen"},
        {"version": 1, "repeat": "hourly"},
    ],
)
def test_a_body_with_missing_unknown_or_malformed_fields_is_refused(body: dict[str, Any]) -> None:
    c, _, _, _ = _client()
    rid = _create(c, "Blumen gießen", "morgen um neun")
    assert _act(c, rid, "change", body).status_code == 422  # noqa: PLR2004


@pytest.mark.req("FA-61")
def test_an_administrator_without_the_member_role_cannot_list_reminders() -> None:
    c, _, _, _ = _client()
    assert c.get(V1, headers={"Authorization": "Bearer t-admin"}).status_code == 403  # noqa: PLR2004


@pytest.mark.req("FA-61")
def test_again_in_an_hour_on_a_delivered_card_delivers_once_more_an_hour_later() -> None:
    # ASS-18-A4 through the card.
    c, s, clock, _ = _client()
    rid = _create(c, "Blumen gießen", "morgen um neun")
    due = datetime(2026, 11, 21, 8, 0, tzinfo=UTC)
    _tick(c, s, due)
    clock.at = due + timedelta(minutes=1)
    r = _act(c, rid, "snooze", {"version": 2})
    assert r.status_code == 200, r.text
    assert r.json()["reminder"]["due_at"] == "2026-11-21T09:01:00Z"
    _tick(c, s, due + timedelta(minutes=59))
    _tick(c, s, due + timedelta(hours=1, minutes=1))
    _tick(c, s, due + timedelta(hours=3))
    assert _lines(s) == ["Erinnerung: Blumen gießen"] * 2


@pytest.mark.req("FA-61")
def test_recurring_reminders_follow_the_installation_setting() -> None:
    assert reminder_settings({})["reminders_recurring"] is True
    assert reminder_settings({})["reminders_keep_days"] == rem.KEEP_DAYS
    assert reminder_settings({"ASSIST_REMINDERS_RECURRING": "off"})["reminders_recurring"] is False
    assert reminder_settings({"ASSIST_REMINDERS_KEEP_DAYS": "7"})["reminders_keep_days"] == 7  # noqa: PLR2004
    for bad in ({"ASSIST_REMINDERS_RECURRING": "ja"}, {"ASSIST_REMINDERS_KEEP_DAYS": "0"}):
        with pytest.raises(SystemExit):
            reminder_settings(bad)
    c, s, _, _ = _client(reminders_recurring=False)
    r = c.post(
        V1,
        headers={**ANNA, "Idempotency-Key": _key()},
        json={"text": "Wochenplan", "when": "jeden Montag um 8"},
    )
    assert r.status_code == 422  # noqa: PLR2004
    assert r.json()["code"] == "ASSIST-REMINDER-REPEAT"
    assert asyncio.run(s.reminders.listing("anna")) == []


# --- the collection of the personal area (Me v2) -----------------------------------


@pytest.mark.req("FA-77")
def test_the_declaration_has_a_reminders_collection_with_time_and_repetition() -> None:
    declaration = load_me_declaration(MANIFEST)
    group = next(g for g in declaration["groups"] if g.get("role") == "reminders")
    assert group["id"] == "reminders"
    assert group["kind"] == "collection"
    assert group["operations"] == ["create", "update", "delete", "end", "renew"]
    types = {f["key"]: f["type"] for f in group["item"]["fields"]}
    assert types["text"] == "text"  # one line, as in the conversation
    assert types["due"] == "datetime"
    assert types["repeat"] == "recurrence"
    assert {"status", "trigger", "delivered_at", "channel"} <= set(types)
    read_only = {f["key"] for f in group["item"]["fields"] if f.get("editable") is False}
    assert read_only == {"status", "trigger", "delivered_at", "channel", "late", "caught_up"}
    assert group["empty_hint"]["de"].startswith("Sie haben keine Erinnerungen geplant.")


@pytest.mark.req("FA-77", "FA-61")
def test_the_personal_area_lists_creates_and_counts_the_reminders() -> None:
    c, s, _, rows = _client()
    _create(c, "Blumen gießen", "morgen um neun")
    r = c.post(
        ITEMS,
        headers={**ANNA, "Idempotency-Key": _key()},
        json={
            "text": "Wochenplan",
            "due": {"at": "2026-11-23T08:00", "tz": "Europe/Berlin"},
            "repeat": {"form": "weekly", "weekdays": ["mo"]},
        },
    )
    assert r.status_code == 201, r.text
    created = r.json()["item"]
    assert r.headers["location"] == f"{ITEMS}/{created['id']}"
    assert created["fields"]["due"] == {"at": "2026-11-23T08:00", "tz": "Europe/Berlin"}
    assert created["fields"]["repeat"] == {"form": "weekly", "weekdays": ["mo"]}
    assert created["fields"]["status"] == "geplant"
    assert created["state"] == "active"
    assert created["operations"] == ["update", "delete", "end"]
    assert rows[-1]["operation"] == "me_reminders_create"
    assert "Wochenplan" not in str(rows[-1])
    listed = _items(c)
    assert [i["fields"]["text"] for i in listed] == ["Blumen gießen", "Wochenplan"]
    assert _items(c, BEN) == []
    group = c.get("/api/v2/me", headers=ANNA).json()["groups"]["reminders"]
    assert group["count"] == 2  # noqa: PLR2004


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    ("body", "pointer", "code"),
    [
        (
            {"text": "X", "due": {"at": "2026-11-20T08:00", "tz": "Europe/Berlin"}},
            "/due",
            "invalid_datetime",
        ),
        (
            {"text": "X", "due": {"at": "2026-03-29T02:30", "tz": "Europe/Berlin"}},
            "/due",
            "invalid_datetime",
        ),
        (
            {"text": "X", "due": {"at": "2028-01-01T08:00", "tz": "Europe/Berlin"}},
            "/due",
            "invalid_datetime",
        ),
        (
            {"text": "X", "due": {"at": "2026-11-23T08:00", "tz": "Mars/Base"}},
            "/due/tz",
            "unknown_time_zone",
        ),
        (
            {"text": "", "due": {"at": "2026-11-23T08:00", "tz": "Europe/Berlin"}},
            "/text",
            "required",
        ),
        ({"due": {"at": "2026-11-23T08:00", "tz": "Europe/Berlin"}}, "/text", "required"),
        ({"text": "X"}, "/due", "required"),
        (
            {
                "text": "X",
                "due": {"at": "2026-11-23T08:00", "tz": "Europe/Berlin"},
                "status": "bestaetigt",
            },
            "/status",
            "read_only",
        ),
        (
            {"text": "X", "due": {"at": "2026-11-23T08:00", "tz": "Europe/Berlin"}, "owner": "ben"},
            "/owner",
            "unknown_key",
        ),
        (
            {
                "text": "X",
                "due": {"at": "2026-11-23T08:00", "tz": "Europe/Berlin"},
                "repeat": {"form": "monthly", "month_day": 40},
            },
            "/repeat",
            "invalid_recurrence",
        ),
    ],
)
def test_a_new_reminder_with_wrong_fields_is_refused_with_field_errors(
    body: dict[str, Any], pointer: str, code: str
) -> None:
    c, s, _, _ = _client()
    r = c.post(ITEMS, headers={**ANNA, "Idempotency-Key": _key()}, json=body)
    assert r.status_code == 422, r.text
    assert {"pointer": pointer, "code": code} in [
        {"pointer": e["pointer"], "code": e["code"]} for e in r.json()["errors"]
    ]
    assert asyncio.run(s.reminders.listing("anna")) == []


@pytest.mark.req("FA-61")
def test_a_change_in_the_personal_area_is_what_the_conversation_lists_and_delivers() -> None:
    # Ticket test "Change via Me reflected in chat" (ASS-18-A2 through Me).
    c, s, clock, rows = _client()
    rid = _create(c, "Blumen gießen", "morgen um neun")
    item = _items(c)[0]
    r = _me(
        c, rid, "update", item["etag"], {"due": {"at": "2026-11-21T11:00", "tz": "Europe/Berlin"}}
    )
    assert r.status_code == 200, r.text
    assert r.json()["item"]["fields"]["due"]["at"] == "2026-11-21T11:00"
    assert rows[-1]["operation"] == "me_reminders_update"
    assert rows[-1]["detail"] == {"objects": ["reminders", "due"], "count": 1}
    listing = asyncio.run(
        rem.answer(
            s.reminders,
            "anna",
            {"absicht": "erinnerungen_zeigen"},
            now=clock(),
            zone=BERLIN,
            lang="de",
        )
    )
    assert isinstance(listing, Listing)
    assert "Blumen gießen: Kommt am Samstag, 21.11.2026, 11:00 Uhr" in listing.text("de")
    _tick(c, s, datetime(2026, 11, 21, 8, 1, tzinfo=UTC))
    assert _lines(s) == []
    _tick(c, s, datetime(2026, 11, 21, 10, 0, 10, tzinfo=UTC))
    assert _lines(s) == ["Erinnerung: Blumen gießen"]
    # The stale ETag of the first read changes nothing.
    again = _me(
        c, rid, "update", item["etag"], {"due": {"at": "2026-11-22T11:00", "tz": "Europe/Berlin"}}
    )
    assert again.status_code == 412  # noqa: PLR2004


@pytest.mark.req("FA-61")
def test_end_and_renew_follow_the_state_of_the_reminder() -> None:
    c, s, clock, _ = _client()
    rid = _create(c, "Blumen gießen", "morgen um neun")
    # Planned: end cancels; renew restores.
    item = _items(c)[0]
    ended = _me(c, rid, "end", item["etag"])
    assert ended.status_code == 200, ended.text
    assert ended.json()["item"]["fields"]["status"] == "abgesagt"
    assert ended.json()["item"]["state"] == "ended"
    assert ended.json()["item"]["operations"] == ["delete", "renew"]
    renewed = _me(c, rid, "renew", ended.json()["item"]["etag"])
    assert renewed.json()["item"]["fields"]["status"] == "geplant"
    # Delivered: renew is "again in an hour", end is "done".
    due = datetime(2026, 11, 21, 8, 0, tzinfo=UTC)
    _tick(c, s, due)
    clock.at = due + timedelta(minutes=5)
    item = _items(c)[0]
    assert item["fields"]["status"] == "zugestellt"
    assert item["fields"]["channel"] == "chat"
    assert item["fields"]["delivered_at"] == {"at": "2026-11-21T09:00", "tz": "Europe/Berlin"}
    snoozed = _me(c, rid, "renew", item["etag"])
    assert snoozed.json()["item"]["fields"]["status"] == "verschoben"
    assert snoozed.json()["item"]["fields"]["due"]["at"] == "2026-11-21T10:05"
    _tick(c, s, due + timedelta(hours=1, minutes=5))
    item = _items(c)[0]
    done = _me(c, rid, "end", item["etag"])
    assert done.json()["item"]["fields"]["status"] == "bestaetigt"
    assert done.json()["item"]["operations"] == ["delete"]
    # Nothing fits any more: 409.
    assert _me(c, rid, "renew", done.json()["item"]["etag"]).status_code == 409  # noqa: PLR2004
    assert _lines(s) == ["Erinnerung: Blumen gießen"] * 2


@pytest.mark.req("FA-61", "SE-52")
def test_deleting_one_reminder_removes_it_and_its_jobs() -> None:
    c, s, _, rows = _client()
    rid = _create(c, "Blumen gießen", "morgen um neun")
    item = _items(c)[0]
    r = _me(c, rid, "delete", item["etag"])
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] == 1
    assert rows[-1]["operation"] == "me_reminders_delete"
    assert rows[-1]["effect"] == "delete"
    assert _items(c) == []
    _tick(c, s, datetime(2026, 11, 21, 8, 1, tzinfo=UTC))
    assert _lines(s) == []


@pytest.mark.req("FA-61")
def test_another_persons_reminder_answers_like_one_that_does_not_exist() -> None:
    c, _, _, _ = _client()
    rid = _create(c, "Bens Sache", "morgen um neun", who=BEN)
    r = c.post(
        f"{ITEMS}/{rid}/end",
        headers={**ANNA, "Idempotency-Key": _key(), "If-Match": '"x"'},
        json={},
    )
    assert r.status_code == 404  # noqa: PLR2004
    assert r.json()["code"] == "unknown_item"


@pytest.mark.req("FA-61", "SE-52")
def test_the_deletion_after_the_retention_writes_one_service_audit_row() -> None:
    # ASS-18-A3: the retention job deletes; the row names the person, never the text.
    c, s, _, rows = _client()
    rid = _create(c, "Blumen gießen", "morgen um neun")
    assert _act(c, rid, "cancel", {"version": 1}).status_code == 200  # noqa: PLR2004
    rows.clear()
    _tick(c, s, FRIDAY + timedelta(days=rem.KEEP_DAYS, minutes=1))
    assert asyncio.run(s.reminders.get("anna", rid)) is None
    assert len(rows) == 1
    row = rows[0]
    assert row["operation"] == "reminder_retire"
    assert row["effect"] == "delete"
    assert row["service_account"] == "assist-timer"
    assert row["object_ref"] == {"type": "person", "id": "anna"}
    assert row["detail"] == {"objects": ["reminders"], "count": 1}
    assert "Blumen" not in str(row)
    # A second round finds nothing more to delete and writes nothing.
    _tick(c, s, FRIDAY + timedelta(days=rem.KEEP_DAYS + 1))
    assert len(rows) == 1
