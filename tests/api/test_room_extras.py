"""Room memory and room reminders on the room page and the module API (F-ASS-21, F-ASS-16).

Membership is checked on the server at every route: a former member gets the
same 404 as for a room that does not exist, on the page and on the API
(ASS-26-A2). Every write leaves one audit row with the room id and no text.
A question in the room carries the room's entries for its members to the
core; a due room reminder gives one line in the room and a notice per member.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.codec import encode_send, signed
from app.channels.web import MemoryWebChat
from app.core import due_event
from app.core.delivery import (
    MAIL,
    NONE,
    Delivery,
    MailError,
    MailSettings,
    MemoryAddresses,
    Prefs,
    Ref,
)
from app.core.group_rooms import GroupRooms, MemoryRoomStore
from app.core.reminders import Job
from app.core.room_memory import MemoryRoomMemory, RoomMemory
from app.core.room_reminders import ROOM_DUE, MemoryRoomReminders, RoomReminder, RoomReminders
from app.core.turn import send_key

from .asgi import Client
from .test_rooms import SECRET, TOKENS, Core, People, add, answer, api, create, page, say

DUE_SECRET = b"due-secret-for-tests-only-0000000"
D_AB = Ref("paperless", "document", "d-ab")
NOW = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def ts(self) -> float:
        return self.now.timestamp()


def client(
    *, delivery: Delivery | None = None, dashed: bool = False
) -> tuple[Client, Installation, Core, list[dict[str, Any]], Clock]:
    core, rows, clock = Core(), list[dict[str, Any]](), Clock()
    rooms = GroupRooms(MemoryRoomStore(), clock=clock.ts)
    store = DashedRoomReminders(rooms) if dashed else MemoryRoomReminders(rooms)
    s = Installation(
        delivery=delivery or Delivery(),
        chat=MemoryWebChat(),
        core=core,
        channel_secret=SECRET,
        rooms=rooms,
        room_memory=RoomMemory(rooms, MemoryRoomMemory(), clock=clock.ts),
        room_reminders=RoomReminders(rooms, store, clock=clock.ts),
        people=People(),
        audit=AuditLog(emit=rows.append),
        due_secret=DUE_SECRET,
        clock=clock,
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, core, rows, clock


class DashedRoomReminders(MemoryRoomReminders):
    """Gives ids back as the database column does: `str(uuid)` with dashes."""

    @staticmethod
    def _dashed(r: RoomReminder) -> RoomReminder:
        return replace(r, id=str(uuid.UUID(r.id)))

    async def listing(self, room_id: str, viewer: str) -> list[RoomReminder]:
        return [self._dashed(r) for r in await super().listing(room_id, viewer)]

    async def cancel(self, room_id: str, actor: str, rid: str, at: datetime) -> RoomReminder | None:
        done = await super().cancel(room_id, actor, uuid.UUID(rid).hex, at)
        return None if done is None else self._dashed(done)


class Sources:
    """D-ab is open to anna and ben only; its title never leaves the archive."""

    async def link(self, person: str, ref: Ref) -> str | None:
        del ref
        return "https://archive.example.org/d-ab" if person in {"anna", "ben"} else None


def ops(rows: list[dict[str, Any]]) -> list[str]:
    return [r["operation"] for r in rows if r.get("operation", "").startswith("room_")]


def keep(c: Client, rid: str, who: str, text: str) -> str:
    r = c.post(f"/rooms/{rid}/memory", headers=page(who), data={"csrf": "c1", "text": text})
    assert r.status_code == 303, r.text
    m = re.search(r"#e-([0-9a-f]{32})$", r.headers["location"])
    assert m is not None
    return m.group(1)


@pytest.mark.req("FA-52", "AR-10")
def test_every_member_sees_changes_and_deletes_the_room_entry_and_each_write_is_audited() -> None:
    c, _, _, rows, _ = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    eid = keep(c, rid, "anna", "Inhalt X")
    [entry] = c.get(f"/api/v1/me/rooms/{rid}/memory", headers=api("ben")).json()["entries"]
    assert (entry["label"], entry["text"], entry["created_by"]) == (
        f"raum:{rid}",
        "Inhalt X",
        "anna",
    )
    html = c.get(f"/rooms/{rid}", headers=page("ben")).text
    assert "Inhalt X" in html and f"?change={eid}" in html
    # "Change" opens the dialog step of the entry with its form.
    html = c.get(f"/rooms/{rid}?change={eid}", headers=page("ben")).text
    assert 'data-operation="room_memory_change"' in html and "Inhalt X" in html
    r = c.post(
        f"/rooms/{rid}/memory/{eid}",
        headers=page("ben"),
        data={"csrf": "c1", "text": "Inhalt Y", "version": "1"},
    )
    assert r.status_code == 303
    [entry] = c.get(f"/api/v1/me/rooms/{rid}/memory", headers=api("anna")).json()["entries"]
    assert (entry["text"], entry["changed_by"], entry["version"]) == ("Inhalt Y", "ben", 2)
    stale = c.post(
        f"/rooms/{rid}/memory/{eid}",
        headers=page("anna"),
        data={"csrf": "c1", "text": "alt", "version": "1"},
    )
    assert stale.status_code == 409
    r = c.post(f"/rooms/{rid}/memory/{eid}/delete", headers=page("anna"), data={"csrf": "c1"})
    assert r.status_code == 303
    assert c.get(f"/api/v1/me/rooms/{rid}/memory", headers=api("ben")).json()["entries"] == []
    memory_rows = [r for r in rows if r.get("operation", "").startswith("room_memory")]
    assert [r["operation"] for r in memory_rows] == [
        "room_memory_create",
        "room_memory_change",
        "room_memory_delete",
    ]
    assert all(r["object_ref"] == {"type": "room", "id": rid} for r in memory_rows)
    assert all("Inhalt" not in str(r) for r in rows)


@pytest.mark.req("FA-54", "AR-10")
def test_a_former_member_gets_404_on_page_and_api_for_the_room_entries() -> None:
    c, _, _, _, _ = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    eid = keep(c, rid, "anna", "Inhalt X")
    assert (
        c.post(f"/rooms/{rid}/leave", headers=page("ben"), data={"csrf": "c1"}).status_code == 303
    )
    assert c.get(f"/api/v1/me/rooms/{rid}/memory", headers=api("ben")).status_code == 404
    assert c.get(f"/api/v1/me/rooms/{rid}/reminders", headers=api("ben")).status_code == 404
    for path, data in (
        (f"/rooms/{rid}/memory", {"text": "noch"}),
        (f"/rooms/{rid}/memory/{eid}", {"text": "neu", "version": "1"}),
        (f"/rooms/{rid}/memory/{eid}/delete", {}),
        (f"/rooms/{rid}/reminders", {"text": "x", "date": "2026-11-24", "time": "10:00"}),
    ):
        r = c.post(path, headers=page("ben"), data={"csrf": "c1", **data})
        assert r.status_code == 404, path
        assert "Inhalt" not in r.text
    assert len(c.get(f"/api/v1/me/rooms/{rid}/memory", headers=api("anna")).json()["entries"]) == 1


@pytest.mark.req("FA-54", "NF-05")
def test_a_question_in_the_room_carries_the_room_entries_to_the_core() -> None:
    c, _, core, _, _ = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    keep(c, rid, "anna", "Abnahme Freitag 10 Uhr")
    assert say(c, rid, "ben", "Wann ist die Abnahme?", ask=True) == 303
    [event] = core.events
    assert event["data"]["room_memory"] == ["Abnahme Freitag 10 Uhr"]


@pytest.mark.req("FA-52")
def test_forms_refuse_unknown_fields_and_malformed_values() -> None:
    c, _, _, _, _ = client()
    rid = create(c)
    eid = keep(c, rid, "anna", "Inhalt X")
    for path, data, status in (
        (f"/rooms/{rid}/memory", {"text": "x", "extra": "1"}, 422),
        (f"/rooms/{rid}/memory", {"text": "x", "origin": "abc"}, 422),
        (f"/rooms/{rid}/memory", {"text": ""}, 422),
        (f"/rooms/{rid}/memory/{eid}", {"text": "x", "version": "v1"}, 422),
        (f"/rooms/{rid}/memory/{'0' * 31}/delete", {}, 422),
        (f"/rooms/{rid}/reminders", {"text": "x", "date": "24.11.2026", "time": "10:00"}, 422),
        (f"/rooms/{rid}/reminders", {"text": "x", "date": "2026-11-23", "time": "09:00"}, 422),
        (f"/rooms/{rid}/reminders/{'0' * 32}/cancel", {}, 404),
    ):
        r = c.post(path, headers=page("anna"), data={"csrf": "c1", **data})
        assert r.status_code == status, (path, data, r.text)
    no_token = c.post(f"/rooms/{rid}/memory", headers=page("anna"), data={"text": "x"})
    assert no_token.status_code == 403


def _due(c: Client, job_id: str, at: datetime) -> int:
    body = due_event.encode(Job(job_id, ROOM_DUE, at))
    headers = due_event.sign(DUE_SECRET, body, now=at.timestamp(), webhook_id=uuid.uuid4().hex)
    return c.post(due_event.PATH, content=body, headers=headers).status_code


@pytest.mark.req("FA-61", "NF-05")
def test_a_room_reminder_is_set_delivered_once_and_cancelled_with_its_name() -> None:
    c, s, _, rows, clock = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    form = {"csrf": "c1", "text": "Abnahme vorbereiten", "date": "2026-11-23", "time": "12:00"}
    assert c.post(f"/rooms/{rid}/reminders", headers=page("anna"), data=form).status_code == 303
    [planned] = c.get(f"/api/v1/me/rooms/{rid}/reminders", headers=api("ben")).json()["reminders"]
    assert (planned["state"], planned["created_by"]) == ("geplant", "anna")
    store = s.room_reminders.store
    [job] = list(store.jobs)
    clock.now = NOW + timedelta(hours=2)
    assert _due(c, job, clock.now) == 200
    assert _due(c, job, clock.now) in {200, 409}
    lines = c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api("ben")).json()["lines"]
    assert [ln["text"] for ln in lines if ln["sender"] == "assistant"] == [
        "Raum-Erinnerung: Abnahme vorbereiten"
    ]
    assert "room_reminder_post" in [r.get("operation") for r in rows]
    second = {**form, "text": "Protokoll schreiben", "time": "18:00"}
    assert c.post(f"/rooms/{rid}/reminders", headers=page("anna"), data=second).status_code == 303
    other = next(
        r["id"]
        for r in c.get(f"/api/v1/me/rooms/{rid}/reminders", headers=api("ben")).json()["reminders"]
        if r["state"] == "geplant"
    )
    r = c.post(f"/rooms/{rid}/reminders/{other}/cancel", headers=page("ben"), data={"csrf": "c1"})
    assert r.status_code == 303
    html = c.get(f"/rooms/{rid}", headers=page("anna")).text
    assert "Ben Berg hat die Raum-Erinnerung abgesagt: Protokoll schreiben" in html
    assert ops(rows).count("room_reminder_cancel") == 1


# -- wishes for the room from the conversation (ASS-26-A1, ASS-27-A1) ----------------


def act(c: Client, event: dict[str, Any], action: dict[str, Any], part: str) -> int:
    """The core's send of a wish for the room, signed like every send of the core."""
    d = event["data"]
    key = send_key(d["instance"], d["room"], d["message_id"], d["room"], part)
    body, headers = signed(
        encode_send(d["room"], action["text"], key, source="assist-core", action=action),
        SECRET,
        now=int(time.time()),
    )
    return c.post("/channel/send", content=body, headers=headers).status_code


def assistant_lines(c: Client, rid: str, who: str = "anna") -> list[str]:
    lines = c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api(who)).json()["lines"]
    return [ln["text"] for ln in lines if ln["sender"] == "assistant"]


def memory_of(c: Client, rid: str, who: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = c.get(
        f"/api/v1/me/rooms/{rid}/memory", headers=api(who)
    ).json()["entries"]
    return entries


@pytest.mark.req("FA-52", "AR-10")
def test_a_wish_to_keep_for_the_room_is_kept_as_the_asker_with_its_evidence() -> None:
    c, _, core, rows, _ = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    assert say(c, rid, "ben", "Vera, halte für den Raum fest: Inhalt X", ask=True) == 303
    [event] = core.events
    wish = {"kind": "memory", "text": "Inhalt X", "refs": []}
    assert answer(c, event, "Ist festgehalten.") == 200
    assert act(c, event, wish, "room_memory") == 200
    # A repeat of the same send changes nothing (one key, one entry).
    assert act(c, event, wish, "room_memory") == 200
    [entry] = memory_of(c, rid, "anna")
    lines = c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api("anna")).json()["lines"]
    question = next(ln for ln in lines if ln["sender"] == "person")
    assert (entry["label"], entry["text"], entry["created_by"], entry["origin_seq"]) == (
        f"raum:{rid}",
        "Inhalt X",
        "ben",
        question["seq"],
    )
    assert memory_of(c, rid, "ben") == [entry]
    assert "Für den Raum festgehalten: Inhalt X" in assistant_lines(c, rid, "ben")
    [row] = [r for r in rows if r.get("operation") == "room_memory_create"]
    assert (row["sub"], row["object_ref"]) == ("ben", {"type": "room", "id": rid})
    assert "Inhalt" not in str(rows)


@pytest.mark.req("FA-61", "AR-10")
def test_a_wish_for_a_room_reminder_is_planned_by_the_time_reader() -> None:
    c, _, core, rows, _ = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    assert say(c, rid, "anna", "Vera, Raum-Erinnerung morgen um 10", ask=True) == 303
    [event] = core.events
    wish = {"kind": "reminder", "text": "Abnahme vorbereiten", "when": "morgen um 10", "refs": []}
    assert act(c, event, wish, "room_reminder") == 200
    [planned] = c.get(f"/api/v1/me/rooms/{rid}/reminders", headers=api("ben")).json()["reminders"]
    assert (planned["text"], planned["created_by"], planned["due_at"]) == (
        "Abnahme vorbereiten",
        "anna",
        "2026-11-24T09:00:00Z",
    )
    [line] = assistant_lines(c, rid)
    assert line.startswith("Raum-Erinnerung") and "Abnahme vorbereiten" in line
    assert ops(rows).count("room_reminder_create") == 1


@pytest.mark.req("FA-61")
def test_a_time_the_reader_cannot_resolve_plans_nothing_and_says_so() -> None:
    c, _, core, rows, _ = client()
    rid = create(c)
    assert say(c, rid, "anna", "Vera, erinnere den Raum irgendwann", ask=True) == 303
    [event] = core.events
    wish = {"kind": "reminder", "text": "Abnahme", "when": "irgendwann", "refs": []}
    assert act(c, event, wish, "room_reminder") == 200
    assert c.get(f"/api/v1/me/rooms/{rid}/reminders", headers=api("anna")).json() == {
        "reminders": []
    }
    [line] = assistant_lines(c, rid)
    assert "nicht angelegt" in line
    assert "room_reminder_create" not in ops(rows)


@pytest.mark.req("FA-54", "AR-10")
def test_a_wish_of_a_former_member_or_without_a_question_is_not_carried_out() -> None:
    c, _, core, rows, _ = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    assert say(c, rid, "ben", "Vera, halte fest: Inhalt X", ask=True) == 303
    [event] = core.events
    assert c.post(f"/rooms/{rid}/leave", headers=page("ben"), data={"csrf": "c1"}).status_code
    wish = {"kind": "memory", "text": "Inhalt X", "refs": []}
    assert act(c, event, wish, "room_memory") == 200
    assert memory_of(c, rid, "anna") == []
    # Another part than the room's: no question it belongs to.
    stale = {**event, "data": {**event["data"], "message_id": "other-0"}}
    assert act(c, stale, wish, "room_memory") == 200
    assert memory_of(c, rid, "anna") == []
    assert "room_memory_create" not in ops(rows)


@pytest.mark.req("FA-52")
def test_a_malformed_wish_is_refused_at_the_boundary() -> None:
    c, _, core, _, _ = client()
    rid = create(c)
    assert say(c, rid, "anna", "Vera, halte fest", ask=True) == 303
    [event] = core.events
    for i, wish in enumerate(
        (
            {"kind": "memory", "text": "x", "refs": [], "by": "ben"},
            {"kind": "delete", "text": "x", "refs": []},
            {"kind": "memory", "text": "", "refs": []},
        )
    ):
        # A key of its own each: the inlet takes every key once.
        other = {**event, "data": {**event["data"], "message_id": f"{i}-0"}}
        assert act(c, other, wish, "room_memory") == 422, wish
    assert memory_of(c, rid, "anna") == []


@pytest.mark.req("FA-54", "SE-11")
def test_an_entry_with_a_source_is_locked_for_cem_and_not_used_while_he_is_present() -> None:
    c, _, core, _, _ = client(delivery=Delivery(refs=Sources()))
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    assert say(c, rid, "ben", "Vera, halte D-ab für den Raum fest", ask=True) == 303
    [event] = core.events
    wish = {"kind": "memory", "text": "Frist laut Akte", "refs": [D_AB.to_json()]}
    assert act(c, event, wish, "room_memory") == 200
    # The room line names no text of an entry with a source.
    assert all("Frist laut Akte" not in ln for ln in assistant_lines(c, rid))
    assert memory_of(c, rid, "anna")[0]["text"] == "Frist laut Akte"
    # While everyone present may open D-ab, the entry goes with a question.
    assert say(c, rid, "anna", "Vera, was ist die Frist?", ask=True) == 303
    assert core.events[-1]["data"]["room_memory"] == ["Frist laut Akte"]
    assert add(c, rid, "cem@example.org") == 303
    [locked] = memory_of(c, rid, "cem")
    assert (locked["locked"], locked["text"]) == (True, "")
    assert "Frist laut Akte" not in c.get(f"/rooms/{rid}", headers=page("cem")).text
    assert say(c, rid, "anna", "Vera, wann ist die Frist?", ask=True) == 303
    assert core.events[-1]["data"].get("room_memory", []) == []


@pytest.mark.req("FA-61", "SE-11")
def test_a_room_reminder_wish_with_a_source_leaves_it_out_when_cem_joined() -> None:
    c, s, core, _, clock = client(delivery=Delivery(refs=Sources()))
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    assert say(c, rid, "anna", "Vera, erinnere den Raum an D-ab", ask=True) == 303
    [event] = core.events
    wish = {
        "kind": "reminder",
        "text": "Akte prüfen",
        "when": "heute um 12",
        "refs": [D_AB.to_json()],
    }
    assert act(c, event, wish, "room_reminder") == 200
    assert add(c, rid, "cem@example.org") == 303
    [job] = list(s.room_reminders.store.jobs)
    clock.now = NOW + timedelta(hours=2)
    assert _due(c, job, clock.now) == 200
    line = assistant_lines(c, rid, "cem")[-1]
    assert "Akte prüfen" in line and "weggelassen" in line
    assert "archive.example.org" not in line and "d-ab" not in line


@pytest.mark.req("FA-61")
def test_room_reminder_ids_as_the_database_gives_them_cancel_from_the_page() -> None:
    # The uuid column gives `str(uuid)` with dashes; page, anchor and route use one form.
    c, _, _, _, _ = client(dashed=True)
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    form = {"csrf": "c1", "text": "Abnahme vorbereiten", "date": "2026-11-23", "time": "12:00"}
    r = c.post(f"/rooms/{rid}/reminders", headers=page("anna"), data=form)
    assert r.status_code == 303
    anchor = r.headers["location"].rsplit("#r-", 1)[1]
    [planned] = c.get(f"/api/v1/me/rooms/{rid}/reminders", headers=api("ben")).json()["reminders"]
    assert planned["id"] == anchor and re.fullmatch(r"[0-9a-f]{32}", anchor)
    html = c.get(f"/rooms/{rid}", headers=page("ben")).text
    assert f'id="r-{anchor}"' in html
    action = re.search(rf'action="(/rooms/{rid}/reminders/[^"]+/cancel)"', html)
    assert action is not None and anchor in action.group(1)
    assert c.post(action.group(1), headers=page("ben"), data={"csrf": "c1"}).status_code == 303
    [cancelled] = c.get(f"/api/v1/me/rooms/{rid}/reminders", headers=api("ben")).json()["reminders"]
    assert cancelled["state"] == "abgesagt"
    # The canonical form with dashes names the same reminder.
    second = {**form, "time": "18:00"}
    assert c.post(f"/rooms/{rid}/reminders", headers=page("anna"), data=second).status_code == 303
    other = next(
        x["id"]
        for x in c.get(f"/api/v1/me/rooms/{rid}/reminders", headers=api("anna")).json()["reminders"]
        if x["state"] == "geplant"
    )
    dashed = str(uuid.UUID(other))
    r = c.post(f"/rooms/{rid}/reminders/{dashed}/cancel", headers=page("anna"), data={"csrf": "c1"})
    assert r.status_code == 303


class _MailOnly:
    async def prefs(self, person: str) -> Prefs:
        del person
        return Prefs(preferred=MAIL, fallback=NONE)


class _RelayAway:
    async def send(self, mail: Any) -> None:
        del mail
        raise MailError("relay away")


@pytest.mark.req("FA-61", "AR-10")
def test_a_notice_no_channel_took_is_on_record() -> None:
    mail = MailSettings("Assistant", "noreply@example.org", "https://a.example/chat", "https://m")
    delivery = Delivery(
        prefs=_MailOnly(),
        mailer=_RelayAway(),
        addresses=MemoryAddresses({"anna": "anna@example.org"}),
        mail=mail,
    )
    c, s, _, rows, clock = client(delivery=delivery)
    rid = create(c)
    form = {"csrf": "c1", "text": "Abnahme", "date": "2026-11-23", "time": "12:00"}
    assert c.post(f"/rooms/{rid}/reminders", headers=page("anna"), data=form).status_code == 303
    [job] = list(s.room_reminders.store.jobs)
    clock.now = NOW + timedelta(hours=2)
    assert _due(c, job, clock.now) == 200
    [row] = [r for r in rows if r.get("operation") == "room_reminder_undelivered"]
    assert "Abnahme" not in str(row)
