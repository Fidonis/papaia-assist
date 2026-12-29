"""One assist-core serves every person (ASS-01; spec F-ASS-02).

The person and her roles come from each signed event, never from the core's
environment: two persons' events run through one worker and each turn is
computed for the person who wrote. An event without a person, with a person
other than its sender or from a source the core does not know is dropped with
one `papaia.audit/1` row. Conversations run side by side; within one room the
order holds (ASS-01-A3).
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import pytest
from papaia_kit.audit import validate_event
from standins.routes import Routes
from unit.test_core_worker import Inbox, Planner, Reader, Sender, Workspace

from app.auth.audit import AuditLog
from app.channels.codec import (
    DirectRoom,
    EventPerson,
    decode_event,
    encode_event,
    event_person,
)
from app.channels.contract import ChannelEvent
from app.core.turn import Outgoing, TurnResult
from app.services.core_worker import (
    AssistantConfig,
    MemoryMutes,
    PersonRuntimes,
    Runtime,
    Worker,
)

WEB = "assist-web"
OWN = "fido"
MEMBER = frozenset({"assist-member"})


def web_event(
    person: str,
    text: str = "Was steht heute an?",
    *,
    mid: str = "m1",
    sender: str | None = None,
    named: EventPerson | None = None,
    source: str = WEB,
    with_person: bool = True,
) -> dict[str, Any]:
    who = sender or person
    room = f"web:{who}"
    members = (who, OWN)
    e = ChannelEvent("web", room, who, who, "message", mid, text, direct=True)
    return encode_event(
        e,
        source=source,
        members=members,
        dm=DirectRoom(room, members),
        person=(named or EventPerson(person, MEMBER)) if with_person else None,
    )


BASE = AssistantConfig(
    assistant="fido", name="Fido", principal="", own_id=OWN, roles={}, trust_level=3
)


def persons_worker(
    inbox: Inbox, *, mutes: MemoryMutes | None = None
) -> tuple[Worker, Sender, list[AssistantConfig], list[dict[str, Any]], list[Any]]:
    built: list[AssistantConfig] = []
    rows: list[dict[str, Any]] = []
    journal: list[Any] = []

    async def no_stops(action: str) -> frozenset[str]:
        return frozenset()

    def build(cfg: AssistantConfig) -> Runtime:
        built.append(cfg)
        return Runtime(
            cfg,
            Planner(),
            Reader(),
            Workspace(),
            lambda k, f: journal.append((k, f)),
            stops=no_stops,
            routes=Routes(),
            mutes=mutes,
        )

    persons = PersonRuntimes(
        BASE,
        build,
        lambda k, f: journal.append((k, f)),
        sources=frozenset({WEB}),
        audit=AuditLog(writer="papaia-assist/assist-core", emit=rows.append),
    )
    sender = Sender()
    w = Worker(inbox, None, sender, lambda k, f: journal.append((k, f)), persons=persons)
    return w, sender, built, rows, journal


@pytest.mark.req("AR-02", "SE-06")
def test_two_persons_get_answers_from_one_worker() -> None:
    inbox = Inbox(
        web_event("anna", mid="a1"), web_event("ben", mid="b1"), web_event("anna", mid="a2")
    )
    w, sender, built, rows, _ = persons_worker(inbox)
    asyncio.run(w.drain())
    rooms = [room for room, _, _ in sender.sent]
    assert rooms.count("web:anna") == 2 and rooms.count("web:ben") == 1  # noqa: PLR2004
    assert all("Teamrunde" in text for _, text, _ in sender.sent)
    assert inbox.rows == {} and rows == []
    # One runtime per person, each for the person of the event, with her roles.
    assert [c.person for c in built] == ["anna", "ben"]
    anna, ben = built
    assert (anna.principal, ben.principal) == ("anna", "ben")
    assert anna.roles == {"anna": MEMBER, OWN: BASE.mandate}
    assert ben.roles == {"ben": MEMBER, OWN: BASE.mandate}
    assert (anna.assistant, anna.own_id) == ("fido", OWN)


@pytest.mark.req("SE-06", "SE-10")
def test_the_roles_come_from_the_event_not_from_an_earlier_one() -> None:
    first = web_event("anna", mid="a1")
    later = web_event("anna", mid="a2", named=EventPerson("anna", frozenset({"assist-admin"})))
    inbox = Inbox(first, later)
    w, sender, built, _, _ = persons_worker(inbox)
    asyncio.run(w.drain())
    assert len(sender.sent) == 2  # noqa: PLR2004
    assert [c.roles["anna"] for c in built] == [MEMBER, frozenset({"assist-admin"})]


@pytest.mark.parametrize(
    ("event", "code"),
    [
        (web_event("anna", with_person=False), "ASSIST-CORE-EVENT-PERSON"),
        (
            web_event("anna", sender="ben", named=EventPerson("anna", MEMBER)),
            "ASSIST-CORE-EVENT-FOREIGN",
        ),
        (web_event("anna", source="matrix://elsewhere"), "ASSIST-CORE-EVENT-SOURCE"),
    ],
    ids=["no-person", "foreign-person", "unknown-source"],
)
@pytest.mark.req("SE-06", "SE-56")
def test_an_event_without_its_own_person_is_dropped_with_an_audit_row(
    event: dict[str, Any], code: str
) -> None:
    inbox = Inbox(event)
    w, sender, built, rows, journal = persons_worker(inbox)
    asyncio.run(w.drain())
    assert sender.sent == [] and built == [] and inbox.rows == {}
    # The window does not wait for an answer that never comes.
    assert sender.typing_off == [event["data"]["room"]]
    [row] = rows
    assert row["result"] == "denied" and row["error_code"] == code
    assert row["operation"] == "conversation_event" and row["sub"] == "assist-core"
    # No person, no room, no text in the row: only who refused what and why.
    assert "anna" not in str(row) and "web:" not in str(row)
    validate_event(row)
    assert ("worker.refused", {"code": code}) in journal


@pytest.mark.req("AR-01", "SE-06")
def test_a_malformed_person_counts_as_none() -> None:
    good = web_event("anna")
    assert event_person(good) == EventPerson("anna", MEMBER)
    for bad in (
        {"id": "anna", "roles": ["assist-member"], "admin": True},
        {"id": "anna"},
        {"id": "an na", "roles": []},
        {"id": "", "roles": []},
        {"id": "anna", "roles": "assist-member"},
        {"id": "anna", "roles": ["a b"]},
        {"id": "anna", "roles": ["x", "x"]},
        {"id": "anna", "roles": [f"r{i}" for i in range(65)]},
        {"id": 7, "roles": []},
        ["anna"],
    ):
        ev = web_event("anna")
        ev["data"]["person"] = bad
        assert event_person(ev) is None, bad


@pytest.mark.req("AR-02")
def test_runtimes_are_kept_for_a_bounded_number_of_persons() -> None:
    built: list[str] = []

    async def no_stops(action: str) -> frozenset[str]:
        return frozenset()

    def build(cfg: AssistantConfig) -> Runtime:
        built.append(cfg.person)
        return Runtime(
            cfg,
            Planner(),
            Reader(),
            Workspace(),
            lambda k, f: None,
            stops=no_stops,
            routes=Routes(),
        )

    persons = PersonRuntimes(BASE, build, lambda k, f: None, sources=frozenset({WEB}), limit=2)

    async def go() -> None:
        for who in ("anna", "ben", "anna", "cem", "ben"):
            ev = web_event(who)
            await persons.runtime_for(ev, decode_event(ev)[0])

    asyncio.run(go())
    # anna is used again before cem comes, so ben is the one let go.
    assert built == ["anna", "ben", "cem", "ben"]


class SlowFor:
    """A turn that holds the answer for one person until released."""

    def __init__(self, slow: str) -> None:
        self.slow, self.release = slow, asyncio.Event()
        self.order: list[str] = []

    async def turn(
        self,
        e: ChannelEvent,
        members: tuple[str, ...],
        dm: DirectRoom | None,
        /,
        *,
        room_memory: tuple[str, ...] = (),
    ) -> TurnResult:
        if e.sender_id == self.slow:
            await self.release.wait()
        self.order.append(f"{e.sender_id}:{e.text}")
        return TurnResult(outgoing=[Outgoing(e.room, f"re {e.text}", f"k-{e.message_id}")])


@pytest.mark.req("NF-02", "OP-04")
def test_a_slow_answer_to_one_person_does_not_hold_up_another() -> None:
    # ASS-01-A3: ben has his answer before anna gets hers; anna's order holds.
    slow = SlowFor("anna")
    sender = Sender()
    w = Worker(Inbox(), slow.turn, sender, lambda k, f: None)

    async def go() -> None:
        serving = asyncio.create_task(w.serve())
        w.submit(web_event("anna", "eins", mid="a1"))
        w.submit(web_event("ben", "hallo", mid="b1"))
        w.submit(web_event("anna", "zwei", mid="a2"))
        for _ in range(100):
            if sender.sent:
                break
            await asyncio.sleep(0)
        assert [room for room, _, _ in sender.sent] == ["web:ben"]
        slow.release.set()
        for _ in range(100):
            if len(sender.sent) == 3:  # noqa: PLR2004
                break
            await asyncio.sleep(0)
        serving.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await serving

    asyncio.run(go())
    assert [t for _, t, _ in sender.sent] == ["re hallo", "re eins", "re zwei"]
    assert slow.order == ["ben:hallo", "anna:eins", "anna:zwei"]


GROUP = "room:" + "a" * 32


def room_event(person: str, text: str, *, mid: str) -> dict[str, Any]:
    """A message of `person` in a group room of the window that anna and ben share."""
    e = ChannelEvent("web", GROUP, person, person, "message", mid, text, direct=False)
    return encode_event(
        e,
        source=WEB,
        members=("anna", "ben", OWN),
        dm=DirectRoom(f"web:{person}", (person, OWN)),
        person=EventPerson(person, MEMBER),
    )


@pytest.mark.req("FA-03")
def test_any_member_lifts_the_mute_of_a_group_room() -> None:
    # One core for all persons (ADR 0060): the mute is the room's own switch.
    mutes = MemoryMutes()
    inbox = Inbox(
        room_event("anna", "Fido, stumm", mid="a1"),
        room_event("ben", "Fido, was steht an?", mid="b1"),
        room_event("ben", "Fido, sprich wieder", mid="b2"),
    )
    w, sender, _, _, _ = persons_worker(inbox, mutes=mutes)
    asyncio.run(w.drain())
    assert inbox.rows == {}
    assert not asyncio.run(mutes.muted(BASE.assistant, "web", GROUP))
    # Silent in between: only the two commands were answered, each in the room.
    assert [room for room, _, _ in sender.sent] == [GROUP, GROUP]
    muted, lifted = (text for _, text, _ in sender.sent)
    assert "Jede Person hier" in muted
    assert "wieder" in lifted


@pytest.mark.req("DS-05")
def test_a_person_whose_run_fails_does_not_hold_up_the_others() -> None:
    journal: list[tuple[str, dict[str, object]]] = []
    ran: list[str] = []

    class Run:
        def __init__(self, cfg: AssistantConfig) -> None:
            self.person = cfg.person

        async def retention(self) -> dict[str, int]:
            ran.append(self.person)
            if self.person == "ben":
                raise ValueError("MARKE-G")
            return {"memory_entries": 1}

    build: Any = Run
    persons = PersonRuntimes(
        BASE, build, lambda k, f: journal.append((k, dict(f))), sources=frozenset({WEB})
    )

    async def go() -> dict[str, int]:
        for name in ("anna", "ben", "carla"):
            event = web_event(name, mid=name)
            assert await persons.runtime_for(event, decode_event(event)[0]) is not None
        return await persons.retention()

    assert asyncio.run(go()) == {"memory_entries": 2}
    assert ran == ["anna", "ben", "carla"]
    assert journal == [("retention.failed", {"error": "ValueError"})]  # the class alone
