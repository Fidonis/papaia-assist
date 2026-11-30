"""Matrix channel provider process (AR-01, AR-08, FA-01, FA-02, NF-01)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from app.channels.codec import decode_event, encode_send, encode_typing_off, signed
from app.channels.contract import ChannelEvent
from app.services.matrix_bridge import Bridge, bridge_app

ANNA, BEN, EVE, BOT = "@anna:x", "@ben:x", "@eve:x", "@vera:x"
SECRET = "whsec_ZGV2LW9ubHktbWF0cml4LWJyaWRnZS1zZWNyZXQ="


class Provider:
    def __init__(self, rooms: dict[str, set[str]], public: frozenset[str] = frozenset()) -> None:
        self.own_id = BOT
        self.public = public
        self.instance = "matrix"
        self.rooms = rooms
        self.typed: list[str] = []
        self.joined: list[str] = []
        self.sent: list[tuple[str, str, str]] = []

    def members(self, room: str) -> set[str]:
        return set(self.rooms[room])

    def invite_only(self, room: str) -> bool:
        return room not in self.public

    def typing(self, room: str, *, seconds: int = 30) -> None:
        self.typed.append(room)

    def stop_typing(self, room: str) -> None:
        self.typed.remove(room)

    def join(self, room: str) -> None:
        self.joined.append(room)

    def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str:
        self.sent.append((room, text, key))
        return "$sent"


def msg(text: str, room: str, sender: str = ANNA, mid: str = "$1") -> ChannelEvent:
    return ChannelEvent("matrix", room, sender, sender, "message", mid, text)


def bridge(
    rooms: dict[str, set[str]], public: frozenset[str] = frozenset()
) -> tuple[Bridge, Provider, list[dict[str, Any]]]:
    p = Provider(rooms, public)
    posted: list[dict[str, Any]] = []
    b = Bridge(p, name="Vera", linked=frozenset({ANNA, BEN}), post=posted.append)
    return b, p, posted


@pytest.mark.req("FA-01", "FA-02", "NF-01")
def test_only_addressed_messages_reach_the_core_with_typing_shown() -> None:
    b, p, posted = bridge({"!g": {ANNA, BEN, BOT}})
    b.handle([msg("Wir sollten Vera fragen", "!g"), msg("Vera, was steht an?", "!g", mid="$2")])
    assert len(posted) == 1 and p.typed == ["!g"]
    e, members, dm = decode_event(posted[0])
    assert e.message_id == "$2" and not e.direct and set(members) == {ANNA, BEN, BOT}
    assert dm is None


@pytest.mark.req("SE-10", "SE-12")
def test_direct_room_is_recognised_and_remembered_for_group_answers() -> None:
    b, _, posted = bridge({"!dm": {ANNA, BOT}, "!g": {ANNA, BEN, BOT}})
    b.discover(["!dm", "!g"])
    b.handle([msg("Vera, was gibt es?", "!g")])
    e, _, dm = decode_event(posted[0])
    assert dm is not None and dm.room == "!dm" and set(dm.members) == {ANNA, BOT}
    assert not e.direct
    b.handle([msg("Hallo", "!dm", mid="$3")])
    e, _, _ = decode_event(posted[1])
    assert e.direct


@pytest.mark.req("SE-06", "FA-09")
def test_invitations_are_accepted_only_from_linked_persons() -> None:
    b, p, _ = bridge({})
    b.invited([("!a", ANNA), ("!e", EVE)])
    assert p.joined == ["!a"]


@pytest.mark.req("AR-08", "FA-06")
def test_send_endpoint_accepts_only_signed_requests_of_the_core() -> None:
    p = Provider({})
    app = bridge_app(p, core_source="assist-core", secret=SECRET)
    body, headers = signed(
        encode_send("!dm", "Hallo", "turn-1", source="assist-core"),
        SECRET,
        now=int(__import__("time").time()),
    )

    async def go() -> tuple[int, int, int]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://b") as c:
            ok = (await c.post("/send", content=body, headers=headers)).status_code
            replay = (await c.post("/send", content=body, headers=headers)).status_code
            bad = (
                await c.post("/send", content=body.replace(b"Hallo", b"Hallo!"), headers=headers)
            ).status_code
            return ok, replay, bad

    ok, replay, bad = asyncio.run(go())
    assert (ok, replay, bad) == (200, 401, 401)  # same webhook id: refused
    assert p.sent == [("!dm", "Hallo", "turn-1")]


@pytest.mark.req("SE-10", "SE-12")
def test_a_direct_room_that_gained_a_member_is_no_longer_offered() -> None:
    b, p, posted = bridge({"!dm": {ANNA, BOT}, "!g": {ANNA, BEN, BOT}})
    b.discover(["!dm", "!g"])
    p.rooms["!dm"].add(BEN)  # Ben was invited or joined later
    b.handle([msg("Vera, was gibt es?", "!g")])
    _, _, dm = decode_event(posted[0])
    assert dm is None
    b.handle([msg("Vera, hallo", "!dm", mid="$4")])
    e, _, _ = decode_event(posted[1])
    assert not e.direct


@pytest.mark.req("SE-10")
def test_a_room_anyone_may_join_is_never_a_direct_room() -> None:
    b, _, posted = bridge({"!open": {ANNA, BOT}}, public=frozenset({"!open"}))
    b.discover(["!open"])
    b.handle([msg("Vera, hallo", "!open")])
    e, _, dm = decode_event(posted[0])
    assert not e.direct and dm is None


@pytest.mark.req("FA-06", "NF-08")
def test_a_repeated_send_reports_the_first_outcome_not_success() -> None:
    class Down(Provider):
        def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str:
            raise ConnectionError

    app = bridge_app(Down({}), core_source="assist-core", secret=SECRET)
    ce = encode_send("!dm", "Hallo", "turn-2", source="assist-core")

    async def go() -> list[int]:
        codes = []
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://b") as c:
            for _ in range(2):  # a fresh signature each time, same event id
                body, headers = signed(ce, SECRET, now=int(__import__("time").time()))
                codes.append((await c.post("/send", content=body, headers=headers)).status_code)
        return codes

    assert asyncio.run(go()) == [503, 503]


@pytest.mark.req("NF-01", "FA-03", "AR-08")
def test_the_core_ends_the_typing_indicator_when_no_answer_comes() -> None:
    p = Provider({})
    p.typed.append("!group")
    app = bridge_app(p, core_source="assist-core", secret=SECRET)
    now = int(__import__("time").time())
    body, headers = signed(
        encode_typing_off("!group", "off-1", source="assist-core"), SECRET, now=now
    )
    forged, _ = signed(
        encode_typing_off("!group", "off-2", source="assist-core"), "whsec_" + "QUFB" * 8, now=now
    )

    async def go() -> tuple[int, int]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://b") as c:
            bad = (await c.post("/typing", content=forged, headers=headers)).status_code
            ok = (await c.post("/typing", content=body, headers=headers)).status_code
            return bad, ok

    assert asyncio.run(go()) == (401, 200)
    assert p.typed == []


def test_an_enabled_channel_does_not_start_without_account_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A Matrix account is a person's only through a link of the platform (ASS-43);
    # no setting names the linked accounts any more (ASS-01-A2).
    from app.services import matrix_bridge  # noqa: PLC0415

    monkeypatch.setenv("ASSIST_MATRIX_ENABLED", "on")
    with pytest.raises(SystemExit, match=matrix_bridge.NO_LINKS):
        matrix_bridge.main()
