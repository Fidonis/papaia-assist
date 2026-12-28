"""What the company keeps in answers (ADR 0072): asked for only where it is switched on and
only where everybody who reads the answer belongs to the organisation."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import httpx
import pytest
from standins.routes import Routes

from app.channels.addressing import Addressing
from app.channels.codec import DirectRoom, EventPerson
from app.channels.contract import ChannelEvent
from app.core.audience import Member, Profile, Room, room_profile
from app.core.content import DataClass
from app.core.planner import ModelPlanner, ModelReader
from app.core.turn import TurnPorts, handle_message
from app.core.turn_gate import LocalGate, TurnContext
from app.models.client import ModelClient
from app.models.gateway import CHAT, MEMORY_HEADER, STRUCTURED
from app.services.core_worker import AssistantConfig, PersonRuntimes, Runtime
from app.services.main import company_memory

ANNA, BEN, BOT = "@anna:example.test", "@ben:example.test", "@vera:example.test"
DM, GROUP = "!dm:example.test", "!group:example.test"
STAFF = frozenset({"staff"})


def _room(room: str, *others: Member, cls: DataClass = DataClass.INTERNAL, age: int = 0) -> Profile:
    members = (Member(ANNA, STAFF, linked=True), Member(BOT, STAFF, linked=True), *others)
    return room_profile(Room(room, members, cls, age, third_party_channel=False), STAFF)


class _Workspace:
    async def mail_unread(self) -> list[Any]:
        return []

    async def calendar_today(self) -> list[Any]:
        return []

    async def mark_done(self, message_id: str) -> None: ...

    async def draft_reply(self, message_id: str, text: str) -> None: ...


def _asked(profiles: dict[str, Profile], room: str = DM, *, on: bool = True) -> list[str | None]:
    """The memory header of every model request of one question; the route is internal."""
    seen: list[str | None] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get(MEMORY_HEADER))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Gern."}}]})

    http = httpx.AsyncClient(transport=httpx.MockTransport(gateway), base_url="http://llm")
    client = ModelClient(http, key="k", routes=Routes(chat="internal").route)
    planner = ModelPlanner(client, model=CHAT)
    ctx = TurnContext(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        lang="de",
        addressing=Addressing(BOT, ("Vera",)),
        profiles=profiles,
        dm_room=DM,
    )
    event = ChannelEvent(
        instance="matrix",
        room=room,
        sender_id=ANNA,
        display_name=ANNA,
        kind="message",
        message_id="m1",
        text="Vera, wann ist Inventur?",
        direct=room == DM,
    )
    ports = TurnPorts(
        planner=planner,
        reader=ModelReader(client, model=STRUCTURED),
        gate=LocalGate(ctx, _Workspace()),
        journal=lambda kind, facts: None,
        company_planner=planner.with_company if on else None,
    )
    asyncio.run(handle_message(event, ctx, ports))
    assert seen, "no model was asked"
    return seen


@pytest.mark.req("SE-14")
def test_the_answer_asks_for_the_entries_only_when_it_is_switched_on() -> None:
    assert _asked({DM: _room(DM)}) == ["company"]
    assert _asked({DM: _room(DM)}, on=False) == [None]


@pytest.mark.req("SE-10", "SE-14")
def test_nobody_from_outside_gets_an_answer_that_knows_them() -> None:
    dm, ben = _room(DM), Member(BEN, STAFF, linked=True)
    guest = Member("@gast:example.org", frozenset(), linked=False)
    assert _asked({DM: dm, GROUP: _room(GROUP, ben)}, GROUP) == ["company"]
    assert _asked({DM: dm, GROUP: _room(GROUP, ben, guest)}, GROUP) == [None]
    # A direct room with a stranger in it, an old member list, a room without a profile.
    assert _asked({DM: _room(DM, guest)}) == [None]
    assert _asked({DM: _room(DM, age=3600)}) == [None]
    assert _asked({DM: dm}, GROUP) == [None]


@pytest.mark.req("SE-14")
def test_a_room_below_the_class_of_the_request_gets_none() -> None:
    assert _asked({DM: _room(DM, cls=DataClass.PUBLIC)}) == [None]
    mixed = {DM: _room(DM), GROUP: replace(_room(GROUP), data_class_ceiling=DataClass.PUBLIC)}
    assert _asked(mixed, GROUP) == [None]


def _worker_asks(members: tuple[str, ...], *, direct: bool) -> list[str | None]:
    """The memory header through the running worker, configured as for a real event."""
    seen: list[str | None] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get(MEMORY_HEADER))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Gern."}}]})

    async def stops(action: str) -> frozenset[str]:
        return frozenset()

    routes = Routes(chat="internal")
    http = httpx.AsyncClient(transport=httpx.MockTransport(gateway), base_url="http://llm")
    client = ModelClient(http, key="k", routes=routes.route)
    planner = ModelPlanner(client, model=CHAT)
    base = AssistantConfig(assistant="vera", name="Vera", principal="", own_id=BOT, roles={})
    event = ChannelEvent(
        instance="matrix",
        room=DM if direct else GROUP,
        sender_id=ANNA,
        display_name=ANNA,
        kind="message",
        message_id="m1",
        text="Vera, wann ist Inventur?",
        direct=direct,
    )

    def journal(kind: str, facts: dict[str, Any]) -> None: ...

    persons = PersonRuntimes(base, lambda cfg: runtime, journal, sources=frozenset())
    runtime = Runtime(
        persons.config_for(event, EventPerson("anna", STAFF)),
        planner,
        ModelReader(client, model=STRUCTURED),
        _Workspace(),
        journal,
        stops=stops,
        routes=routes,
        company_planner=planner.with_company,
    )
    asyncio.run(runtime.turn(event, members, None if direct else DirectRoom(DM, (ANNA, BOT))))
    assert seen, "no model was asked"
    return seen


@pytest.mark.req("SE-10", "SE-14")
def test_the_worker_asks_in_the_direct_room_and_not_beside_other_members() -> None:
    """Assistant knows only the person who asks, so another member is a stranger to it."""
    assert set(_worker_asks((ANNA, BOT), direct=True)) == {"company"}
    assert set(_worker_asks((ANNA, BEN, BOT), direct=False)) == {None}


@pytest.mark.req("AR-04")
def test_the_reader_never_asks_and_the_field_is_no_part_of_the_body() -> None:
    seen: list[httpx.Request] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    http = httpx.AsyncClient(transport=httpx.MockTransport(gateway), base_url="http://llm")
    client = ModelClient(http, key="k", routes=Routes().route)
    asyncio.run(ModelReader(client, model=STRUCTURED).read_text("summarize_content", "x"))
    planner = ModelPlanner(client, model=CHAT).with_company(DataClass.CONFIDENTIAL)
    asyncio.run(planner.plan([{"role": "user", "content": "x"}], []))
    assert [r.headers.get(MEMORY_HEADER) for r in seen] == [None, "company"]
    assert b"company" not in seen[1].content


def test_the_setting_is_off_by_default_and_takes_two_values() -> None:
    assert company_memory({}) is False
    assert company_memory({"ASSIST_COMPANY_MEMORY": "off"}) is False
    assert company_memory({"ASSIST_COMPANY_MEMORY": " on "}) is True
    with pytest.raises(SystemExit):
        company_memory({"ASSIST_COMPANY_MEMORY": "yes"})
