"""Group rooms in the chat window: pages, module API and the room's channel (F-ASS-17, F-ASS-19).

Members are added through the core's people lookup (exact match only, RE-51);
whoever is no member gets the same 404 as for a room that does not exist, on
the page and on the API (ASS-21-A3). A question to the assistant goes to
assist-core with the room's member list; its answer is kept only when the
member list is unchanged under the room lock, otherwise it is computed again
for the new members (ASS-23-A1).
"""

from __future__ import annotations

import json
import re
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.codec import encode_send, signed
from app.channels.disclosure import display_name
from app.channels.web import MemoryWebChat
from app.core.group_rooms import PLACEHOLDER, GroupRooms, MemoryRoomStore
from app.core.turn import send_key
from app.services.gate_link import GateClient
from app.services.main import room_settings

from .asgi import Client

SECRET = "whsec_" + "QkJC" * 8
PEOPLE = ("anna", "ben", "cem", "dora")
TOKENS = {f"t-{p}": Caller(p, frozenset({"assist-member"}), name=p.title()) for p in PEOPLE}
D_AB = "[D-ab]"


class Core:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def deliver(self, event: dict[str, Any]) -> bool:
        self.events.append(event)
        return True


class People:
    """Stand-in of the core's people lookup through assist-gate: exact names only."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    async def people_lookup(self, person: str, query: str) -> list[dict[str, str]]:
        self.asked.append((person, query))
        found = {"Ben Berg": "ben", "cem@example.org": "cem", "Erik Eck": "erik"}
        sub = found.get(query)
        return [{"sub": sub, "display_name": query}] if sub else []


def client(
    stops: frozenset[str] = frozenset(),
    *,
    at: float | None = None,
) -> tuple[Client, Installation, Core, People, list[dict[str, Any]]]:
    """A module with rooms; `at` freezes the clock of rooms and pages at that epoch.

    The channel's signature still carries the real time: the module checks its
    freshness against the real clock.
    """
    core, people, rows = Core(), People(), list[dict[str, Any]]()

    async def stored(target: Any) -> frozenset[str]:
        del target
        return stops

    def epoch() -> float:
        return time.time() if at is None else at

    s = Installation(
        stored_stops=stored,
        chat=MemoryWebChat(),
        core=core,
        channel_secret=SECRET,
        rooms=GroupRooms(MemoryRoomStore(), clock=epoch),
        people=people,
        audit=AuditLog(emit=rows.append),
        clock=lambda: datetime.fromtimestamp(epoch(), UTC),
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s, core, people, rows


def page(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer t-{who}", "Cookie": "assist_csrf=c1"}


def api(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer t-{who}"}


def create(c: Client, name: str = "Projekt Nord") -> str:
    r = c.post("/rooms", headers=page("anna"), data={"csrf": "c1", "name": name})
    assert r.status_code == 303, r.text
    m = re.fullmatch(r"/rooms/([0-9a-f]{32})", r.headers["location"])
    assert m is not None
    return m.group(1)


def add(c: Client, rid: str, q: str, who: str = "anna") -> int:
    return c.post(
        f"/rooms/{rid}/members", headers=page(who), data={"csrf": "c1", "q": q}
    ).status_code


def say(c: Client, rid: str, who: str, text: str, *, ask: bool = False) -> int:
    data = {"csrf": "c1", "text": text, **({"ask": "1"} if ask else {})}
    return c.post(f"/rooms/{rid}/messages", headers=page(who), data=data).status_code


def answer(c: Client, event: dict[str, Any], text: str, part: str = "answer") -> int:
    d = event["data"]
    key = send_key(d["instance"], d["room"], d["message_id"], d["room"], part)
    body, headers = signed(
        encode_send(d["room"], text, key, source="assist-core"), SECRET, now=int(time.time())
    )
    return c.post("/channel/send", content=body, headers=headers).status_code


def wired(gate: httpx.MockTransport) -> tuple[Client, Installation]:
    """Rooms with the people lookup exactly as `room_settings` wires it: the gate client."""
    grant = SimpleNamespace(
        gate=GateClient(
            httpx.AsyncClient(transport=gate, base_url="http://gate"),
            caller="assist-api",
            secret=SECRET,
        )
    )
    wiring = room_settings(
        {"ASSIST_DB_DSN": "postgresql://unused/assist"}, {"registry_grant": grant}
    )
    s = Installation(
        chat=MemoryWebChat(),
        channel_secret=SECRET,
        rooms=GroupRooms(MemoryRoomStore()),
        people=wiring["people"],
        audit=AuditLog(emit=list[dict[str, Any]]().append),
    )
    return Client(create_app(s, StaticVerifier(TOKENS))), s


@pytest.mark.req("SE-10", "SE-56")
def test_a_member_is_added_through_the_gate_client_that_room_settings_wires() -> None:
    # ASS-21-A1 in a real deployment: the add-member route reaches assist-gate's lookup.
    asked: list[dict[str, Any]] = []

    def gate(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/internal/people/lookup"
        assert request.headers["x-assist-caller"] == "assist-api"
        asked.append(json.loads(request.content))
        return httpx.Response(200, json={"people": [{"sub": "ben", "display_name": "Ben Berg"}]})

    c, _ = wired(httpx.MockTransport(gate))
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    assert [a["q"] for a in asked] == ["Ben Berg"]
    assert all(a["person"] == "anna" for a in asked)
    members = c.get(f"/api/v1/me/rooms/{rid}/members", headers=api("ben")).json()
    assert [m["person"] for m in members["members"]] == ["anna", "ben"]


@pytest.mark.req("SE-10")
def test_an_unreachable_gate_refuses_the_lookup_and_adds_nobody() -> None:
    def gate(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    c, _ = wired(httpx.MockTransport(gate))
    rid = create(c)
    r = c.post(f"/rooms/{rid}/members", headers=page("anna"), data={"csrf": "c1", "q": "Ben Berg"})
    assert r.status_code < 500
    assert "The search for people does not answer right now." in r.text
    members = c.get(f"/api/v1/me/rooms/{rid}/members", headers=api("anna")).json()
    assert [m["person"] for m in members["members"]] == ["anna"]


@pytest.mark.req("SE-10", "SE-56")
def test_anna_creates_a_room_and_adds_ben_and_cem_through_the_people_lookup() -> None:
    # ASS-21-A1: all three see room and member list; anna's message reaches both.
    c, _, _, people, rows = client()
    rid = create(c)
    assert add(c, rid, "Ben Berg") == 303
    assert add(c, rid, "cem@example.org") == 303
    assert people.asked == [("anna", "Ben Berg"), ("anna", "cem@example.org")]
    assert say(c, rid, "anna", "Guten Morgen") == 303
    for who in ("anna", "ben", "cem"):
        listed = c.get("/api/v1/me/rooms", headers=api(who)).json()
        assert [r["id"] for r in listed["rooms"]] == [rid]
        members = c.get(f"/api/v1/me/rooms/{rid}/members", headers=api(who)).json()
        assert [m["person"] for m in members["members"]] == ["anna", "ben", "cem"]
        text = c.get(f"/rooms/{rid}", headers=page(who)).text
        assert "Projekt Nord" in text and "Ben Berg" in text
        # The page script redraws the lines without reloading the page.
        assert "Guten Morgen" in c.get(f"/rooms/{rid}/lines", headers=page(who)).text
    ops = [r["operation"] for r in rows if r.get("event") == "operation"]
    assert ops == ["room_create", "room_member_add", "room_member_add", "room_message"]
    assert all("Guten Morgen" not in repr(r) and "Ben Berg" not in repr(r) for r in rows)


@pytest.mark.req("SE-10", "SE-56")
def test_the_room_page_says_what_the_assistant_uses_and_that_human_lines_are_not_filtered() -> None:
    c, *_ = client()
    rid = create(c)
    text = c.get(f"/rooms/{rid}", headers=page("anna")).text
    assert "Assistant only uses in this room what all members may see." in text
    assert "What members write here themselves, all members see." in text
    assert (
        "Assistant only uses in this room what all members may see."
        in c.get("/rooms", headers=page("anna")).text
    )


@pytest.mark.req("SE-10", "AR-10")
def test_dora_gets_404_like_for_a_room_that_does_not_exist() -> None:
    # ASS-21-A3: room, lines and member list over page and API.
    c, *_ = client()
    rid = create(c)
    say(c, rid, "anna", "Vertraulich: MARKE-R")
    missing = "0" * 32
    for room in (rid, missing):
        for path, headers in (
            (f"/rooms/{room}", page("dora")),
            (f"/rooms/{room}/lines", page("dora")),
            (f"/api/v1/me/rooms/{room}", api("dora")),
            (f"/api/v1/me/rooms/{room}/lines", api("dora")),
            (f"/api/v1/me/rooms/{room}/members", api("dora")),
        ):
            r = c.get(path, headers=headers)
            assert r.status_code == 404, path
            assert "MARKE-R" not in r.text and "Projekt Nord" not in r.text
        for path, data in (
            (f"/rooms/{room}/messages", {"csrf": "c1", "text": "Hallo"}),
            (f"/rooms/{room}/members", {"csrf": "c1", "q": "Erik Eck"}),
            (f"/rooms/{room}/leave", {"csrf": "c1"}),
        ):
            assert c.post(path, headers=page("dora"), data=data).status_code == 404
    bodies = {c.get(f"/api/v1/me/rooms/{r}", headers=api("dora")).text for r in (rid, missing)}
    assert len(bodies) == 1


@pytest.mark.req("SE-10")
def test_cem_leaves_and_anna_removes_ben() -> None:
    # ASS-21-A4.
    c, _, _, _, rows = client()
    rid = create(c)
    add(c, rid, "Ben Berg")
    add(c, rid, "cem@example.org")
    assert (
        c.post(f"/rooms/{rid}/leave", headers=page("cem"), data={"csrf": "c1"}).status_code == 303
    )
    r = c.post(f"/rooms/{rid}/members/anna/remove", headers=page("ben"), data={"csrf": "c1"})
    assert r.status_code == 403  # ben is no manager
    r = c.post(f"/rooms/{rid}/members/ben/remove", headers=page("anna"), data={"csrf": "c1"})
    assert r.status_code == 303
    for gone in ("ben", "cem"):
        assert c.get("/api/v1/me/rooms", headers=api(gone)).json() == {"rooms": []}
        assert c.get(f"/rooms/{rid}", headers=page(gone)).status_code == 404
    members = c.get(f"/api/v1/me/rooms/{rid}/members", headers=api("anna")).json()
    assert [m["person"] for m in members["members"]] == ["anna"]
    ops = [r["operation"] for r in rows if r.get("event") == "operation"]
    assert ops[-2:] == ["room_leave", "room_member_remove"]


@pytest.mark.req("SE-56")
def test_forms_need_their_token_and_take_no_other_field() -> None:
    c, *_ = client()
    assert c.post("/rooms", headers=page("anna"), data={"name": "X"}).status_code == 403
    rid = create(c)
    r = c.post("/rooms", headers=page("anna"), data={"csrf": "c1", "name": "X", "owner": "ben"})
    assert r.status_code == 422
    for bad in ("", "x" * 81):
        r = c.post("/rooms", headers=page("anna"), data={"csrf": "c1", "name": bad})
        assert r.status_code == 422
    r = c.post(f"/rooms/{rid}/members", headers=page("anna"), data={"csrf": "c1", "q": "Be*"})
    assert r.status_code == 422
    assert add(c, rid, "Niemand Hier") == 422
    assert say(c, rid, "anna", "x" * 4001) == 422


@pytest.mark.req("SE-10", "AR-08")
def test_a_question_goes_to_the_core_with_the_rooms_members_and_the_answer_is_stamped() -> None:
    # ASS-21-A2: the answer appears in the room, marked as machine-made, naming the asker.
    c, s, core, _, _ = client()
    rid = create(c)
    add(c, rid, "Ben Berg")
    add(c, rid, "cem@example.org")
    assert say(c, rid, "ben", "Was gilt laut Vertrag?", ask=True) == 303
    [event] = core.events
    d = event["data"]
    assert d["room"] == f"room:{rid}" and d["direct"] is False and d["sender_id"] == "ben"
    assert d["members"] == ["anna", "ben", "cem", s.assistant_account]
    assert d["dm"] == {"room": "web:ben", "members": ["ben", s.assistant_account]}
    assert s.assistant_account in d["mentions"]
    # The asker as the person of the turn, with the roles of her token (ASS-01).
    assert d["person"] == {"id": "ben", "roles": ["assist-member"]}
    assert answer(c, event, "Laut D-alle gilt A.") == 200
    api_lines = c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api("cem")).json()["lines"]
    last = api_lines[-1]
    assert last["sender"] == "assistant" and last["asked_by"] == "ben"
    assert last["text"] == "Laut D-alle gilt A." and last["placeholder"] is False
    html = c.get(f"/rooms/{rid}/lines", headers=page("anna")).text
    assert display_name("Assistant", "en", channel="web") in html and "Answer to Ben" in html


@pytest.mark.req("SE-10", "SE-12")
def test_cem_joining_during_the_answer_gets_a_new_computation_not_the_old_answer() -> None:
    # ASS-23-A1 over the channel: the first answer is thrown away, the question
    # goes to the core again with cem among the members.
    c, _, core, _, _ = client()
    rid = create(c)
    add(c, rid, "Ben Berg")
    say(c, rid, "anna", "Was steht in D-ab?", ask=True)
    first = core.events[0]
    add(c, rid, "cem@example.org")
    assert answer(c, first, f"Laut {D_AB} gilt A.") == 200
    assert len(core.events) == 2
    again = core.events[1]["data"]
    assert "cem" in again["members"] and again["message_id"] != first["data"]["message_id"]
    assert again["text"] == "Was steht in D-ab?"
    # Computed again without the asker's token at hand: her person, no roles.
    assert again["person"] == {"id": "anna", "roles": []}
    for who in ("anna", "ben", "cem"):
        assert D_AB not in c.get(f"/rooms/{rid}/lines", headers=page(who)).text
    # A late repeat of the first answer is not taken either.
    assert answer(c, first, f"{D_AB}") == 200
    assert D_AB not in c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api("cem")).text


@pytest.mark.req("SE-10", "SE-12")
def test_a_later_member_sees_the_placeholder_on_page_and_api() -> None:
    # ASS-23-A2.
    c, _, core, _, _ = client()
    rid = create(c)
    add(c, rid, "Ben Berg")
    say(c, rid, "anna", "Was steht in D-ab?", ask=True)
    assert answer(c, core.events[0], f"Laut {D_AB} gilt A.") == 200
    add(c, rid, "cem@example.org")
    html = c.get(f"/rooms/{rid}/lines", headers=page("cem")).text
    lines = c.get(f"/api/v1/me/rooms/{rid}/lines", headers=api("cem")).json()["lines"]
    assert D_AB not in html and D_AB not in repr(lines)
    assert PLACEHOLDER in html
    assert [ln["text"] for ln in lines if ln["sender"] == "assistant"] == [PLACEHOLDER]
    assert D_AB in c.get(f"/rooms/{rid}/lines", headers=page("ben")).text


@pytest.mark.req("AR-08")
def test_an_answer_for_a_room_without_a_pending_question_is_not_kept() -> None:
    c, *_ = client()
    rid = create(c)
    fake = {"data": {"instance": "web", "room": f"room:{rid}", "message_id": "x-0"}}
    assert answer(c, fake, "Untergeschoben") == 200
    assert "Untergeschoben" not in c.get(f"/rooms/{rid}/lines", headers=page("anna")).text
    bad = {"data": {"instance": "web", "room": "room:../x", "message_id": "x-0"}}
    assert answer(c, bad, "x") == 422


@pytest.mark.req("FA-73")
def test_an_emergency_stop_holds_questions_in_a_room() -> None:
    # F-ASS-29: under a stop nothing goes to the core; people still talk.
    c, _, core, _, _ = client(stops=frozenset({"installation"}))
    rid = create(c)
    add(c, rid, "Ben Berg")
    assert say(c, rid, "anna", "Was steht in D-ab?", ask=True) == 303
    assert say(c, rid, "ben", "Guten Morgen") == 303
    assert core.events == []
    text = c.get(f"/rooms/{rid}/lines", headers=page("ben")).text
    assert "Was steht in D-ab?" in text and "Guten Morgen" in text
