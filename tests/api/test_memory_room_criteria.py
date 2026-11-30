"""Memory and room criteria through assist-api and the turn of assist-core (ASS-07 to ME-10).

The room's question goes from assist-api to a runtime of assist-core with the
script model, exactly as the event leaves the window; the model request the
script records is the evidence. D-ab is open to anna and ben, never to cem.
One test per criterion, named in its docstring; persons and markers are
synthetic and never reach an audit row.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from unit.test_memory_runtime import Setup

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.codec import decode_event, encode_send, event_memory, signed
from app.channels.web import MemoryWebChat, room_of
from app.core.content import DataClass
from app.core.delivery import Delivery, MailSettings, MemoryAddresses, Prefs, Ref, plain_text
from app.core.group_rooms import GroupRooms, MemoryRoomStore
from app.core.memory import BLOCKED, PERSONAL, SOURCE, MemoryEntry, SourceRef
from app.core.reminder_intents import CREATE, ReminderAction
from app.core.reminders import TEXT_SOURCE, Job, MemoryReminders, deliver
from app.core.room_memory import MemoryRoomMemory, RoomMemory
from app.core.shared import MemoryShared
from app.db.export import export_person

from .asgi import Client
from .test_me_v2 import BASE
from .test_me_v2 import Tokens as MeTokens
from .test_me_v2 import h as me_header
from .test_room_extras import act
from .test_rooms import SECRET, TOKENS, Core, People, add, answer, api, create, page, say

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "docs" / "me" / "papaia-assist.schema.json"
BOT = "vera-bot"
D_AB = SourceRef("paperless", "document", "d-ab", DataClass.INTERNAL)
READS = {"anna": {"d-ab"}, "ben": {"d-ab"}, "cem": set[str]()}


class Archive:
    """`check_access` of the archive through the gate, per person; never a title."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    async def link(self, person: str, ref: Ref) -> str | None:
        self.asked.append((person, ref.resource_id))
        return "https://archive.example.org/d" if ref.resource_id in READS[person] else None


def _entry(content: str, *refs: SourceRef) -> MemoryEntry:
    now = int(time.time())
    return MemoryEntry(
        "anna",
        content,
        "fact",
        room_of("anna"),
        "m1",
        now - 60,
        SOURCE if refs else PERSONAL,
        True,
        now + 86_400,
        False,
        source_refs=refs,
        created_at=now - 60,
    )


def _client() -> tuple[Client, Installation, Core, list[dict[str, Any]]]:
    core, rows = Core(), list[dict[str, Any]]()
    rooms = GroupRooms(MemoryRoomStore())
    s = Installation(
        chat=MemoryWebChat(),
        core=core,
        channel_secret=SECRET,
        rooms=rooms,
        room_memory=RoomMemory(rooms, MemoryRoomMemory()),
        people=People(),
        audit=AuditLog(emit=rows.append),
        shared=MemoryShared(),
        delivery=Delivery(refs=Archive()),
        assistant_account=BOT,
    )
    assert s.shared is not None
    for content, refs in (("MARKE-G-P Kaffee schwarz.", ()), ("MARKE-G-AB Frist 3.12.", (D_AB,))):
        asyncio.run(s.shared.remember(_entry(content, *refs)))
    return Client(create_app(s, StaticVerifier(TOKENS))), s, core, rows


def _core_request(event: dict[str, Any]) -> str:
    """The event in anna's runtime of assist-core; the script model's recorded request."""
    core = Setup()
    asyncio.run(core.rt.turn(*decode_event(event), room_memory=event_memory(event)))
    assert core.planner.requests, "the question reached the model"
    return json.dumps(core.planner.requests[-1], ensure_ascii=False)


def _room(c: Client, *people: str) -> str:
    rid = create(c)
    for q in people:
        assert add(c, rid, q) == 303
    return rid


# -- ASS-07 the person's entries in a group room -------------------------------------


@pytest.mark.req("FA-54", "SE-11")
def test_ass_07_a2_in_a_room_with_cem_neither_entry_reaches_the_model() -> None:
    """ASS-07-A2: room anna, ben, cem: MARKE-G-P and MARKE-G-AB both miss the request."""
    c, _, core, rows = _client()
    rid = _room(c, "Ben Berg", "cem@example.org")
    assert say(c, rid, "anna", "Vera, was steht an?", ask=True) == 303
    [event] = core.events
    sent = _core_request(event)
    assert "MARKE-G-P" not in sent and "MARKE-G-AB" not in sent
    assert "MARKE" not in json.dumps(rows)


@pytest.mark.req("FA-54", "SE-11")
def test_ass_07_a3_in_a_room_with_ben_the_source_entry_reaches_the_model_the_personal_not() -> None:
    """ASS-07-A3: room anna and ben: MARKE-G-AB in the request, MARKE-G-P not."""
    c, s, core, rows = _client()
    rid = _room(c, "Ben Berg")
    assert say(c, rid, "anna", "Vera, was steht an?", ask=True) == 303
    [event] = core.events
    sent = _core_request(event)
    assert "MARKE-G-AB Frist 3.12." in sent and "MARKE-G-P" not in sent
    # Every member was checked for D-ab, with that member's own rights.
    assert {p for p, _ in s.delivery.refs.asked} >= {"anna", "ben"}  # type: ignore[union-attr]
    assert "MARKE" not in json.dumps(rows)


@pytest.mark.req("FA-54", "SE-11")
def test_ass_07_a3_memory_off_keeps_the_own_entries_out_of_the_room() -> None:
    """ASS-07-A3 with ASS-11-A2: with "memory off" no own entry goes into a room either."""
    c, s, core, _ = _client()
    assert s.shared is not None
    asyncio.run(s.shared.save_settings("anna", {"learning_mode": "off"}))
    rid = _room(c, "Ben Berg")
    assert say(c, rid, "anna", "Vera, was steht an?", ask=True) == 303
    assert "MARKE-G-AB" not in _core_request(core.events[-1])


@pytest.mark.req("FA-54", "NF-05")
def test_ass_07_a4_the_effective_entries_are_the_request_and_the_answers_metadata() -> None:
    """ASS-07-A4: the effective entries equal the request; the answer names them."""
    c, s, core, _ = _client()
    rid = _room(c, "Ben Berg")
    r = c.post(
        f"/rooms/{rid}/memory", headers=page("ben"), data={"csrf": "c1", "text": "Abnahme Fr"}
    )
    assert r.status_code == 303
    effective = c.get(f"/api/v1/me/rooms/{rid}/memory/effective", headers=api("anna")).json()
    ids = [e["id"] for e in effective["entries"]]
    texts = [e["text"] for e in effective["entries"]]
    assert texts == ["Abnahme Fr", "MARKE-G-AB Frist 3.12."]
    assert ids[0].startswith("room:") and ids[1].startswith("personal:")
    assert say(c, rid, "anna", "Vera, was steht an?", ask=True) == 303
    [event] = core.events
    assert list(event_memory(event)) == texts
    sent = _core_request(event)
    assert all(t in sent for t in texts)
    assert answer(c, event, "Freitag ist die Abnahme.") == 200
    lines = c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api("anna")).json()["lines"]
    [answered] = [ln for ln in lines if ln["sender"] == "assistant"]
    assert answered["memory_used"] == ids
    # Ben sees the room's entry as used, never anna's own.
    lines = c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api("ben")).json()["lines"]
    [answered] = [ln for ln in lines if ln["sender"] == "assistant"]
    assert answered["memory_used"] == ids[:1]
    # Whoever is no member gets the room's 404, not the entries.
    other = c.get(f"/api/v1/me/rooms/{rid}/memory/effective", headers=api("cem"))
    assert other.status_code == 404 and "MARKE" not in other.text
    assert s.shared is not None


# -- ASS-26 a room entry written after a source -------------------------------------


@pytest.mark.req("FA-54", "SE-11")
def test_ass_26_a4_a_room_entry_after_d_ab_is_quelle_and_empty_and_unused_for_cem() -> None:
    """ASS-26-A4: label `quelle` naming D-ab; for cem no text, no source; never in a request."""
    c, _, core, rows = _client()
    rid = _room(c, "Ben Berg")
    assert say(c, rid, "anna", "Vera, halte D-ab für den Raum fest", ask=True) == 303
    [event] = core.events
    wish = {
        "kind": "memory",
        "text": "MARKE-R-AB Frist laut D-ab",
        "refs": [Ref(*_ref()).to_json()],
    }
    assert act(c, event, wish, "room_memory") == 200
    [entry] = c.get(f"/api/v1/me/rooms/{rid}/memory", headers=api("anna")).json()["entries"]
    assert (entry["rights"], entry["sources"]) == ("quelle", [Ref(*_ref()).to_json()])
    assert add(c, rid, "cem@example.org") == 303
    [locked] = c.get(f"/api/v1/me/rooms/{rid}/memory", headers=api("cem")).json()["entries"]
    assert (locked["rights"], locked["locked"], locked["text"], locked["sources"]) == (
        "quelle",
        True,
        "",
        [],
    )
    assert "d-ab" not in c.get(f"/rooms/{rid}", headers=page("cem")).text
    # cem in the room: the entry goes into nobody's request, whoever asks.
    for who in ("anna", "ben", "cem"):
        assert say(c, rid, who, "Vera, was ist die Frist?", ask=True) == 303
        assert "MARKE-R-AB" not in json.dumps(event_memory(core.events[-1]))
    assert "MARKE-R-AB" not in _core_request(core.events[-3])
    assert "MARKE" not in json.dumps(rows)


def _ref() -> tuple[str, str, str]:
    return (D_AB.catalog_id, D_AB.resource_type, D_AB.resource_id)


# -- ASS-09 and ME-10 the export --------------------------------------------------


class _Db:
    """assist-db's export function in small: SQL rows of the person's tables."""

    def __init__(self, state: Installation) -> None:
        self.state = state

    def transaction(self) -> Any:
        class _Tx:
            async def __aenter__(self) -> None: ...

            async def __aexit__(self, *exc: object) -> None: ...

        return _Tx()

    async def execute(self, *args: object) -> None: ...

    async def fetchval(self, query: str, person: str) -> str:
        assert self.state.shared is not None
        stamp = "2026-11-23T09:00:00+00:00"
        entries = [
            {
                "id": eid,
                "owner": e.owner,
                "content": e.content,
                "kind": e.kind,
                "label": e.label,
                "label_room": e.label_room,
                "source_refs": [r.as_json() for r in e.source_refs],
                "data_class": int(e.data_class),
                "purpose": e.purpose,
                "state": e.state,
                "origin_room": e.origin_room,
                "origin_msg": e.origin_message,
                "origin_at": stamp,
                "created_at": stamp,
                "expires_at": stamp,
                "confirmed": e.confirmed,
                "derived": e.derived,
                "deleted_at": None,
            }
            for eid, e in await self.state.shared.memory(person)
        ]
        reminders = [
            {
                "id": r.id,
                "owner": r.owner,
                "text": r.text,
                "due_at": stamp,
                "tz": r.tz,
                "state": r.state,
                "label": r.label,
                "refs": [ref.to_json() for ref in r.refs],
            }
            for r in await self.state.reminders.listing(person)
        ]
        tables = {"memory_entries": entries, "reminders": reminders, "web_chat_lines": []}
        return json.dumps({"person": person, "tables": tables})


def _export_client() -> tuple[Client, Installation, MeTokens]:
    tokens = MeTokens()
    state = Installation(shared=MemoryShared(), reminders=MemoryReminders())

    async def exporter(person: str) -> dict[str, Any]:
        return await export_person(_Db(state), caller=person, person=person)

    state.exporter = exporter
    return Client(create_app(state, tokens)), state, tokens


@pytest.mark.req("DS-08", "DS-06")
def test_ass_09_a3_an_administrator_cannot_name_another_person_for_the_export() -> None:
    """ASS-09-A3: ada's token with anna's id is refused; no parameter chooses a person."""
    c, s, tokens = _export_client()
    assert s.shared is not None
    asyncio.run(s.shared.remember(_entry("MARKE-A Annas Eintrag.")))
    tokens.callers["t-ada"] = Caller(
        "ada", frozenset({"assist-admin", "assist-member"}), auth_time=int(time.time())
    )
    for query in ("person=anna", "sub=anna", "owner=anna", "subject=anna", "for=anna"):
        refused = c.get(f"{BASE}/data/export?{query}", headers=me_header("t-ada"))
        assert refused.status_code == 400, query
        assert "MARKE-A" not in refused.text
    own = c.get(f"{BASE}/data/export", headers=me_header("t-ada"))
    assert own.status_code == 200 and own.json()["person"] == "ada"
    assert "MARKE-A" not in own.text and "anna" not in own.text


@pytest.mark.req("DS-08", "FA-54")
def test_me_10_a5_the_export_has_a_json_schema_in_the_repository_and_matches_it() -> None:
    """ME-10-A5: the format of the module's export file as JSON Schema; the export is valid.

    With ASS-06-A5: a blocked entry is in it as blocked and without content.
    """
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    c, s, tokens = _export_client()
    assert s.shared is not None
    asyncio.run(s.shared.remember(_entry("MARKE-P Kurze Antworten.")))
    blocked = asyncio.run(s.shared.remember(_entry("MARKE-Q Frist 3.12.", D_AB)))
    asyncio.run(s.shared.block_memory("anna", blocked))
    asyncio.run(
        s.reminders.create(
            "anna",
            "Blumen gießen",
            datetime(2026, 12, 1, 8, tzinfo=UTC),
            "Europe/Berlin",
            max_active=5,
        )
    )
    anna = tokens.token(sub="anna", auth_age=0)
    r = c.get(f"{BASE}/data/export", headers=me_header(anna))
    assert r.status_code == 200
    body = r.json()
    jsonschema.validate(body, schema, cls=jsonschema.Draft202012Validator)
    rows = {row["id"]: row for row in body["tables"]["memory_entries"]}
    assert rows[blocked]["state"] == BLOCKED and "content" not in rows[blocked]
    assert "MARKE-Q" not in r.text and "MARKE-P Kurze Antworten." in r.text
    # A blocked entry with its content would not match the format.
    leaked = json.loads(json.dumps(body))
    leaked["tables"]["memory_entries"] = [
        {**row, "content": "x"} for row in leaked["tables"]["memory_entries"]
    ]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(leaked, schema, cls=jsonschema.Draft202012Validator)


# -- ASS-17 a reminder written after a shown source ----------------------------------

FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)
MAIL = MailSettings(
    sender_name="Assistant",
    sender_address="noreply@example.org",
    chat_url="https://assistant.example.org/chat",
    notifications_url="https://me.example.org/notifications",
)
ANNA = {"t-anna": Caller("anna", frozenset({"assist-member"}), azp="assist-web")}


class _Outbox:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, mail: EmailMessage) -> None:
        self.sent.append(mail)


class _MailFirst:
    async def prefs(self, person: str) -> Prefs:
        return Prefs("mail", "none")


def _anna_page() -> dict[str, str]:
    return {"Authorization": "Bearer t-anna", "Cookie": "assist_csrf=c1"}


def _core_wish(c: Client, action: ReminderAction) -> int:
    key = "turn-" + "5" * 32
    ce = encode_send(
        room_of("anna"), "Karte folgt.", key, source="assist-core", action=action.to_json()
    )
    body, headers = signed(ce, SECRET, now=int(time.time()))
    return c.post("/channel/send", content=body, headers=headers).status_code


@pytest.mark.req("FA-41", "SE-13")
def test_ass_17_a5_the_mail_of_a_reminder_after_d_ab_has_the_fixed_sentence_not_the_marker() -> (
    None
):
    """ASS-17-A5: the card keeps D-ab; saved as `quelle`; the mail: fixed sentence and link."""
    outbox = _Outbox()
    delivery = Delivery(
        prefs=_MailFirst(),
        mailer=outbox,
        addresses=MemoryAddresses({"anna": "anna@example.org"}),
        mail=MAIL,
    )
    s = Installation(
        chat=MemoryWebChat(),
        channel_secret=SECRET,
        reminders=MemoryReminders(),
        delivery=delivery,
        clock=lambda: FRIDAY,
    )
    c = Client(create_app(s, StaticVerifier(ANNA)))
    wish = ReminderAction(
        CREATE, "de", text="MARKE-D-AB Frist prüfen", when="morgen um neun", refs=(Ref(*_ref()),)
    )
    assert _core_wish(c, wish) == 200
    [card] = [ln for ln in asyncio.run(s.chat.lines("anna")) if ln.sender == "card"]
    html = c.get("/chat/lines", headers=_anna_page()).text
    assert f'name="card" value="{card.seq}"' in html
    form = {
        "csrf": "c1",
        "text": "MARKE-D-AB Frist prüfen",
        "date": "2026-11-21",
        "time": "09:00",
        "repeat": "none",
    }
    # A card that is none of the person's own is refused; nothing is saved.
    assert (
        c.post("/chat/reminders", headers=_anna_page(), data={**form, "card": "999"}).status_code
        == 422
    )
    assert asyncio.run(s.reminders.listing("anna")) == []
    r = c.post("/chat/reminders", headers=_anna_page(), data={**form, "card": str(card.seq)})
    assert r.status_code == 303
    [saved] = asyncio.run(s.reminders.listing("anna"))
    assert (saved.label, saved.refs) == (TEXT_SOURCE, (Ref(*_ref()),))
    due = datetime(2026, 11, 21, 8, tzinfo=UTC)

    async def send(job: Job) -> bool:
        async def free(owner: str) -> bool:
            return False

        await deliver(s.reminders, s.chat, job, now=due, stopped=free, delivery=delivery)
        return True

    store = s.reminders
    assert isinstance(store, MemoryReminders)
    asyncio.run(store.fire_due(due + timedelta(seconds=1), send))
    [mail] = outbox.sent
    body = plain_text(mail)
    assert "Eine Erinnerung von Ihnen ist fällig." in body
    assert "https://assistant.example.org/chat" in body
    assert "MARKE-D-AB" not in body and "MARKE-D-AB" not in str(mail["Subject"])
    assert "d-ab" not in body and "paperless" not in body
