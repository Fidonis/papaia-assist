"""The processing in assist-core: from the stored event to the sent answer.

AR-02, NF-09, FA-06, FA-73: an event is processed once, also after a restart;
answers go out through the channel provider with the turn's key; a stop set in
the database is honoured on the next event.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from standins.routes import Routes

from app.channels.codec import DirectRoom, decode_event, encode_event
from app.channels.contract import ChannelEvent
from app.channels.outbound import SendOutcome
from app.core.content import DataClass
from app.core.platform_tools import PlatformTool, RoomContext, ToolError, placeholder
from app.core.reminder_intents import LIST_TOOL
from app.core.room_checks import Question
from app.core.room_intents import MEMORY_TOOL
from app.core.shared import MemoryShared
from app.core.turn import Outgoing, PlannerStep, Proposal, TurnResult
from app.services.core_worker import AssistantConfig, Runtime, Worker

ANNA, BEN, BOT = "@anna:x", "@ben:x", "@vera:x"


def ev(
    text: str,
    *,
    room: str = "!dm",
    sender: str = ANNA,
    mid: str = "$1",
    members: tuple[str, ...] = (ANNA, BOT),
    dm: str | None = "!dm",
    dm_members: tuple[str, ...] = (ANNA, BOT),
) -> dict[str, Any]:
    e = ChannelEvent("matrix", room, sender, sender, "message", mid, text, direct=room == "!dm")
    direct = DirectRoom(dm, dm_members) if dm else None
    return encode_event(e, source="matrix://dev", members=members, dm=direct)


class Inbox:
    def __init__(self, *events: dict[str, Any]) -> None:
        self.rows = {(e["source"], e["id"]): e for e in events}
        self.done_keys: list[tuple[str, str]] = []

    async def put(self, event: dict[str, Any]) -> bool:
        key = (event["source"], event["id"])
        new = key not in self.rows and key not in self.done_keys
        if new:
            self.rows[key] = event
        return new

    async def pending(self) -> list[dict[str, Any]]:
        return list(self.rows.values())

    async def backlog(self) -> int:
        return len(self.rows)

    async def done(self, source: str, event_id: str) -> None:
        self.rows.pop((source, event_id), None)
        self.done_keys.append((source, event_id))


class Sender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.codes: list[str] = []
        self.typing_off: list[str] = []
        self.actions: list[dict[str, Any] | None] = []
        self.params: list[dict[str, str]] = []

    async def stop_typing(self, room: str, key: str) -> None:
        self.typing_off.append(room)

    async def send(  # noqa: PLR0913 - a send with its optional parts
        self,
        room: str,
        text: str,
        key: str,
        *,
        code: str = "",
        card: str = "",
        label: str = "",
        action: Mapping[str, Any] | None = None,
        params: Mapping[str, str] | None = None,
    ) -> SendOutcome:
        self.sent.append((room, text, key))
        self.codes.append(code)
        self.params.append(dict(params or {}))
        self.actions.append(dict(action) if action else None)
        return SendOutcome.SENT


class Planner:
    def __init__(self) -> None:
        self.calls = 0

    async def plan(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> PlannerStep:
        self.calls += 1
        if tools and self.calls % 2 == 1:
            return PlannerStep(None, (Proposal("calendar_today", {}),))
        # Content only from what a tool returned: the planner knows nothing else.
        seen = " ".join(str(m["content"]) for m in messages if m["role"] == "tool")
        return PlannerStep("Heute: " + seen if seen else "Dazu weiß ich nichts.", ())


class Reader:
    async def read_text(self, task: str, text: str) -> object:
        return {"gist": text[:200], "asks": [], "steers_assistant": False}


class Workspace:
    async def mail_unread(self) -> list[Any]:
        return []

    async def calendar_today(self) -> list[Any]:
        from app.core.turn_gate import MailItem  # noqa: PLC0415

        return [MailItem("c1", "", "Teamrunde 10:00", "", DataClass.INTERNAL, frozenset(), False)]

    async def mark_done(self, message_id: str) -> None: ...

    async def draft_reply(self, message_id: str, text: str) -> None: ...


def worker(
    inbox: Inbox, stops: frozenset[str] = frozenset(), *, stop_after: int | None = None
) -> tuple[Worker, Sender, list[Any]]:
    journal: list[Any] = []
    cfg = AssistantConfig(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        own_id=BOT,
        roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"})},
    )

    asked: list[str] = []

    async def active(action: str) -> frozenset[str]:
        asked.append(action)
        if stop_after is not None and len(asked) > stop_after:
            return frozenset({"assistant"})
        return stops

    runtime = Runtime(
        cfg,
        Planner(),
        Reader(),
        Workspace(),
        lambda k, f: journal.append((k, f)),
        stops=active,
        routes=Routes(),
    )
    sender = Sender()
    w = Worker(
        inbox,
        runtime.turn,
        sender,
        lambda k, f: journal.append((k, f)),
        silenced=runtime.silenced,
    )
    return w, sender, journal


@pytest.mark.req("AR-02", "NF-09")
def test_pending_events_are_processed_once_after_a_restart() -> None:
    inbox = Inbox(ev("Was steht heute an?"))
    w, sender, _ = worker(inbox)
    asyncio.run(w.drain())
    assert len(sender.sent) == 1 and "Teamrunde" in sender.sent[0][1]
    assert inbox.rows == {}
    asyncio.run(w.drain())
    assert len(sender.sent) == 1


@pytest.mark.req("FA-05", "FA-06")
def test_disclosure_once_per_room_and_stable_keys() -> None:
    inbox = Inbox()
    w, sender, _ = worker(inbox)

    async def go() -> None:
        for mid in ("$1", "$2"):
            e = ev("Was steht heute an?", mid=mid)
            await inbox.put(e)
            await w.process(e)

    asyncio.run(go())
    first, second = (t for _, t, _ in sender.sent)
    assert "KI-Assistant" in first and "KI-Assistant" not in second
    assert len({k for *_, k in sender.sent}) == 2  # noqa: PLR2004


@pytest.mark.req("FA-73", "NF-06")
def test_a_stop_in_the_database_silences_the_assistant() -> None:
    inbox = Inbox(ev("Was steht heute an?"))
    w, sender, _ = worker(inbox, stops=frozenset({"assistant"}))
    asyncio.run(w.drain())
    assert sender.sent == [] and inbox.rows == {}


@pytest.mark.req("SE-12", "SE-10")
def test_group_room_with_a_new_member_gets_the_neutral_text_only() -> None:
    e = ev("Vera, was steht heute an?", room="!group", members=(ANNA, BOT, BEN), dm="!dm")
    inbox = Inbox(e)
    w, sender, _ = worker(inbox)
    asyncio.run(w.drain())
    rooms = {room: text for room, text, _ in sender.sent}
    assert "Teamrunde" not in rooms["!group"] and "Teamrunde" in rooms["!dm"]


@pytest.mark.req("AR-01")
def test_a_malformed_event_is_dropped_and_journalled_without_content() -> None:
    bad = ev("Hallo")
    bad["data"]["sender_id"] = ""
    inbox = Inbox(bad)
    w, sender, journal = worker(inbox)
    asyncio.run(w.drain())
    assert sender.sent == [] and inbox.rows == {}
    assert ("worker.refused", {"code": "ASSIST-CHANNEL-CONTRACT"}) in journal


@pytest.mark.req("AR-02", "NF-09")
def test_inlet_hands_each_new_event_once_to_the_worker() -> None:
    import time as _time  # noqa: PLC0415

    import httpx  # noqa: PLC0415

    from app.channels.codec import signed  # noqa: PLC0415
    from app.services.main import core_app  # noqa: PLC0415

    secret = "whsec_ZGV2LW9ubHktbWF0cml4LWJyaWRnZS1zZWNyZXQ="
    inbox = Inbox()
    w, _, _ = worker(inbox)
    app = core_app(inbox, secrets={"matrix://dev": secret}, worker=w)
    e = ev("Was steht heute an?")

    async def go() -> list[int]:
        codes = []
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://c"
        ) as c:
            for _ in range(2):
                body, headers = signed(e, secret, now=int(_time.time()))
                codes.append((await c.post("/inlet", content=body, headers=headers)).status_code)
        return codes

    assert asyncio.run(go()) == [202, 202]
    assert w.queue.qsize() == 1 and len(inbox.rows) == 1


@pytest.mark.req("FA-06", "AR-08")
@pytest.mark.parametrize(
    ("status", "outcome"),
    [(200, "sent"), (503, "retry"), (504, "needs_review"), (401, "needs_review")],
)
def test_channel_sender_maps_the_providers_answer(status: int, outcome: str) -> None:
    import httpx  # noqa: PLC0415

    from app.services.core_worker import HttpChannelSender  # noqa: PLC0415

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json={})

    async def go() -> str:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="http://b"
        ) as http:
            s = HttpChannelSender(http, secret="whsec_ZGV2LW9ubHktbWF0cml4LWJyaWRnZS1zZWNyZXQ=")
            return (await s.send("!dm", "Hallo", "turn-1")).value

    assert asyncio.run(go()) == outcome
    assert seen[0].url.path == "/send" and "webhook-signature" in seen[0].headers


def _rooms_sent(e: dict[str, Any]) -> dict[str, list[str]]:
    w, sender, _ = worker(Inbox(e))
    asyncio.run(w.drain())
    out: dict[str, list[str]] = {}
    for room, text, _ in sender.sent:
        out.setdefault(room, []).append(text)
    return out


@pytest.mark.req("SE-10", "SE-12")
def test_a_direct_room_with_a_third_member_gets_no_answer() -> None:
    # Ben joined Anna's former direct room; Anna asks in the group room.
    e = ev(
        "Vera, was steht heute an?",
        room="!group",
        members=(ANNA, BOT, BEN),
        dm="!dm",
        dm_members=(ANNA, BOT, BEN),
    )
    rooms = _rooms_sent(e)
    assert set(rooms) == {"!group"}
    assert all("Teamrunde" not in t for t in rooms["!group"])


@pytest.mark.req("SE-10", "SE-12")
def test_asking_in_the_former_direct_room_itself_reveals_nothing() -> None:
    e = ev("Vera, was steht heute an?", room="!dm", members=(ANNA, BOT, BEN), dm="!dm")
    e["data"]["direct"] = False
    rooms = _rooms_sent(e)
    assert all("Teamrunde" not in t for t in rooms.get("!dm", []))


@pytest.mark.req("SE-10")
def test_a_direct_flag_does_not_count_when_more_members_are_in_the_room() -> None:
    e = ev("Was steht heute an?", room="!dm", members=(ANNA, BOT, BEN), dm=None)
    rooms = _rooms_sent(e)
    assert all("Teamrunde" not in t for t in rooms.get("!dm", []))


@pytest.mark.req("FA-73", "NF-06")
def test_a_stop_set_during_a_turn_holds_back_the_answer() -> None:
    inbox = Inbox(ev("Was steht heute an?"))
    w, sender, journal = worker(inbox, stop_after=2)  # set after the read decision
    asyncio.run(w.drain())
    assert sender.sent == []
    assert ("worker.stopped", {}) in journal


@pytest.mark.req("AR-02", "NF-09")
def test_an_event_both_queued_and_pending_is_processed_once() -> None:
    e = ev("Was steht heute an?")
    inbox = Inbox(e)
    w, sender, _ = worker(inbox)

    async def go() -> None:
        w.submit(e)
        await w.drain()
        await w.process(await w.queue.get())

    asyncio.run(go())
    assert len(sender.sent) == 1


@pytest.mark.req("FA-03")
def test_a_mute_is_kept_by_the_runtime_for_the_room() -> None:
    w, sender, _ = worker(Inbox())
    mute = ev("Vera, stumm", room="!group", members=(ANNA, BOT, BEN), mid="$m")
    ask = ev("Vera, was steht heute an?", room="!group", members=(ANNA, BOT, BEN), mid="$q")

    async def go() -> None:
        await w.process(mute)
        await w.process(ask)

    asyncio.run(go())
    assert len(sender.sent) == 1  # only the confirmation of the mute


@pytest.mark.req("AR-05", "FA-60")
def test_only_the_tools_of_connected_sources_are_offered() -> None:
    # Without a calendar the planner gets no calendar tool and cannot claim
    # that there are no appointments.
    offered: list[set[str]] = []

    class Recording:
        async def plan(
            self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
        ) -> PlannerStep:
            offered.append({t["function"]["name"] for t in tools})
            return PlannerStep("Ich sehe keinen Kalender.", ())

    async def active(action: str) -> frozenset[str]:
        return frozenset()

    cfg = AssistantConfig(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        own_id=BOT,
        roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"})},
        tools=frozenset({"mail_unread", "mail_mark_done", "mail_draft_reply"}),
    )
    runtime = Runtime(
        cfg, Recording(), Reader(), Workspace(), lambda k, f: None, stops=active, routes=Routes()
    )
    asyncio.run(runtime.turn(*decode_event(ev("Was steht heute an?"))))
    assert offered == [{"mail_unread", "mail_mark_done", "mail_draft_reply"}]


# Shared state with the pages (ADR 0019).

PERSON = "kc-anna"


class Scripted:
    """Planner that plays the given steps and records the system prompts."""

    def __init__(self, *steps: PlannerStep) -> None:
        self.steps = list(steps)
        self.systems: list[str] = []

    async def plan(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> PlannerStep:
        self.systems.append(str(messages[0]["content"]))
        return self.steps.pop(0) if self.steps else PlannerStep("Gut.", ())


class Mails(Workspace):
    async def mail_unread(self) -> list[Any]:
        from app.core.turn_gate import MailItem  # noqa: PLC0415

        return [
            MailItem("m1", "a@b.example", "Hallo", "Text", DataClass.INTERNAL, frozenset(), True)
        ]


def shared_runtime(
    planner: Any, shared: MemoryShared, *, sensitive: bool = False
) -> tuple[Runtime, list[Any]]:
    journal: list[Any] = []

    async def active(action: str) -> frozenset[str]:
        return frozenset()

    async def check(text: str) -> bool:
        return sensitive

    cfg = AssistantConfig(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        own_id=BOT,
        roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"}), BEN: frozenset({"staff"})},
        person=PERSON,
    )
    runtime = Runtime(
        cfg,
        planner,
        Reader(),
        Mails(),
        lambda k, f: journal.append((k, f)),
        stops=active,
        routes=Routes(),
        shared=shared,
        sensitive=check,
    )
    return runtime, journal


def say(runtime: Runtime, text: str, **over: Any) -> Any:
    return asyncio.run(runtime.turn(*decode_event(ev(text, **over))))


@pytest.mark.req("FA-77", "SE-20")
def test_levels_come_from_the_settings_page_of_the_person() -> None:
    shared = MemoryShared()
    mark = PlannerStep(None, (Proposal("mail_mark_done", {"message_id": "m1"}),))
    runtime, journal = shared_runtime(Scripted(mark), shared)
    say(runtime, "Markiere m1")
    assert [f["outcome"] for k, f in journal if k == "turn.decision"] == ["propose"]
    asyncio.run(shared.save_settings(PERSON, {"levels": {"mail.mark": 0}}))
    runtime, journal = shared_runtime(Scripted(mark), shared)
    say(runtime, "Markiere m1", mid="$2")
    assert [f["outcome"] for k, f in journal if k == "turn.decision"] == ["deny"]


@pytest.mark.req("FA-76", "SE-52")
@pytest.mark.sector("G-18")
def test_reads_of_a_turn_reach_the_transparency_page() -> None:
    shared = MemoryShared()
    runtime, _ = shared_runtime(Scripted(PlannerStep(None, (Proposal("mail_unread", {}),))), shared)
    say(runtime, "Was gibt es Neues?")
    reads = asyncio.run(shared.reads(PERSON))
    assert [r["sources"] for r in reads] == [["mail"]]


@pytest.mark.req("FA-50", "FA-51", "FA-54")
def test_the_person_can_have_something_remembered_and_it_is_used_only_where_allowed() -> None:
    shared = MemoryShared()
    planner = Scripted()
    runtime, journal = shared_runtime(planner, shared)
    out = say(runtime, "Vera, merk dir: Antworten bitte kurz")
    assert "merken?" in out.outgoing[-1].text.lower()
    assert asyncio.run(shared.memory(PERSON)) == []  # only after the card (ASS-47-A1)
    say(runtime, "Speichern", mid="$1s")
    [(_, entry)] = asyncio.run(shared.memory(PERSON))
    assert entry.content == "Antworten bitte kurz" and entry.confirmed
    say(runtime, "Was steht an?", mid="$2")
    assert "Antworten bitte kurz" in planner.systems[-1]
    say(runtime, "Vera, was steht an?", room="!group", members=(ANNA, BOT, BEN), mid="$3")
    assert "Antworten bitte kurz" not in planner.systems[-1]  # never in a group room


@pytest.mark.req("FA-53", "FA-51")
@pytest.mark.parametrize(
    ("text", "settings", "sensitive"),
    [
        ("Vera, merk dir: ich bin schwanger", None, False),  # word list
        ("Vera, merk dir: ich gehe Donnerstag zur Kur", None, True),  # model check
        ("Vera, merk dir: Antworten bitte kurz", {"learning_mode": "off"}, False),
        ("Vera, merk dir: Ben mag keinen Kaffee", None, False),  # another person
    ],
)
def test_some_statements_are_never_remembered(
    text: str, settings: dict[str, Any] | None, sensitive: bool
) -> None:
    shared = MemoryShared()
    if settings:
        asyncio.run(shared.save_settings(PERSON, settings))
    runtime, _ = shared_runtime(Scripted(), shared, sensitive=sensitive)
    out = say(runtime, text)
    assert asyncio.run(shared.memory(PERSON)) == []
    assert len(out.outgoing) == 1


@pytest.mark.req("FA-54")
def test_nothing_is_remembered_from_a_group_room() -> None:
    shared = MemoryShared()
    runtime, _ = shared_runtime(Scripted(), shared)
    say(runtime, "Vera, merk dir: Antworten bitte kurz", room="!group", members=(ANNA, BOT, BEN))
    assert asyncio.run(shared.memory(PERSON)) == []


@pytest.mark.req("FA-03", "FA-52")
def test_forget_that_deletes_the_last_entry_of_the_room() -> None:
    shared = MemoryShared()
    runtime, _ = shared_runtime(Scripted(), shared)
    say(runtime, "Vera, merk dir: Antworten bitte kurz")
    say(runtime, "Speichern", mid="$1s")
    say(runtime, "Vera, merk dir: Termine lieber vormittags", mid="$2")
    say(runtime, "Speichern", mid="$2s")
    say(runtime, "Vera, vergiss das", mid="$3")
    assert [e.content for _, e in asyncio.run(shared.memory(PERSON))] == ["Antworten bitte kurz"]


@pytest.mark.req("NF-01", "FA-03")
def test_a_muted_room_gets_its_typing_indicator_ended() -> None:
    w, sender, _ = worker(Inbox())
    members = (ANNA, BOT, BEN)

    async def go() -> None:
        await w.process(ev("Vera, stumm", mid="$m", room="!group", members=members))
        await w.process(ev("Vera, was steht an?", mid="$q", room="!group", members=members))

    asyncio.run(go())
    assert sender.typing_off == ["!group"]  # only the event without an answer there


@pytest.mark.req("FA-54", "SE-06")
def test_the_memory_of_the_person_is_never_loaded_for_someone_else() -> None:
    shared = MemoryShared()
    loaded: list[str] = []
    original = shared.memory

    async def spy(person: str) -> list[Any]:
        loaded.append(person)
        return await original(person)

    shared.memory = spy  # type: ignore[method-assign]
    runtime, _ = shared_runtime(Scripted(), shared)
    say(runtime, "Was steht an?", room="!bendm", sender=BEN, members=(BEN, BOT), dm=None)
    assert loaded == []


@pytest.mark.req("FA-03", "FA-05")
def test_a_new_name_from_the_settings_page_holds_at_once_and_is_introduced_again() -> None:
    shared = MemoryShared()
    runtime, _ = shared_runtime(Scripted(), shared)
    first = say(runtime, "Vera, wer bist du?", room="!group", members=(ANNA, BOT, BEN))
    assert "Vera" in first.outgoing[0].text
    asyncio.run(shared.save_settings(PERSON, {"assistant_name": "Lotte"}))
    old = say(runtime, "Vera, hilfe", room="!group", members=(ANNA, BOT, BEN), mid="$2")
    assert old.outgoing == []  # the old name no longer addresses it
    new = say(runtime, "Lotte, was steht an?", room="!group", members=(ANNA, BOT, BEN), mid="$3")
    assert any("Lotte" in o.text and "KI" in o.text for o in new.outgoing)  # introduced again


@pytest.mark.req("FA-01")
def test_others_address_the_assistant_by_its_new_name_too() -> None:
    shared = MemoryShared()
    asyncio.run(shared.save_settings(PERSON, {"assistant_name": "Lotte"}))
    runtime, journal = shared_runtime(Scripted(), shared)
    say(runtime, "Lotte, was steht an?", room="!group", members=(ANNA, BOT, BEN), sender=BEN)
    assert ("turn.not_principal", {"direct": False}) in journal


# Tool servers of the platform (ADR 0032).


class Remote:
    def __init__(self) -> None:
        self.asked = 0
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.rooms: list[RoomContext | None] = []
        self.tool = PlatformTool(
            server="wiki",
            tool="search_pages",
            description="Search the pages of the wiki.",
            schema={"type": "object", "additionalProperties": False, "properties": {}},
            pin="sha256:p1",
            data_class=DataClass.INTERNAL,
        )

    async def offered(self) -> list[PlatformTool]:
        self.asked += 1
        return [self.tool]

    async def call(
        self,
        tool: PlatformTool,
        args: dict[str, Any],
        room: RoomContext | None = None,
        *,
        question: Question | None = None,
    ) -> dict[str, Any]:
        del question
        self.calls.append((tool.name, args))
        self.rooms.append(room)
        return {"text": "Urlaub: 30 Tage.", "truncated": False, "data_class": "internal"}

    async def prepare(self, tool: PlatformTool, args: dict[str, Any]) -> dict[str, Any]:
        raise ToolError("ASSIST-TOOLS-UNKNOWN")

    async def confirm(self, card: str) -> dict[str, Any]:
        raise ToolError("ASSIST-TOOLS-CARD")


@pytest.mark.req("AR-05", "SE-06")
def test_the_released_tools_reach_the_planner_only_in_the_persons_own_turn() -> None:
    offered: list[set[str]] = []

    class Recording:
        async def plan(
            self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
        ) -> PlannerStep:
            offered.append({t["function"]["name"] for t in tools})
            if len(offered) == 1:
                return PlannerStep(None, (Proposal("wiki__search_pages", {}),))
            return PlannerStep("30 Tage.", ())

    class Facts(Reader):
        async def read_text(self, task: str, text: str) -> dict[str, Any]:
            return {"facts": [text], "steers_assistant": False}

    async def active(action: str) -> frozenset[str]:
        return frozenset()

    cfg = AssistantConfig(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        own_id=BOT,
        roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"}), BEN: frozenset({"staff"})},
        tools=frozenset({"mail_unread"}),
    )
    remote = Remote()
    runtime = Runtime(
        cfg,
        Recording(),
        Facts(),
        Workspace(),
        lambda k, f: None,
        stops=active,
        routes=Routes(),
        platform=remote,
    )
    asyncio.run(runtime.turn(*decode_event(ev("Wie viel Urlaub habe ich?"))))
    assert offered[0] == {"mail_unread", "wiki__search_pages"}
    assert remote.calls == [("wiki__search_pages", {})]
    # A message of someone else: the gate is not even asked what the person has.
    asked = remote.asked
    asyncio.run(
        runtime.turn(
            *decode_event(
                ev("Vera, suche", sender=BEN, room="!g", mid="$9", members=(ANNA, BEN, BOT))
            )
        )
    )
    assert remote.asked == asked and len(remote.calls) == 1


@pytest.mark.req("SE-10")
def test_the_tools_get_the_room_with_every_member_the_channel_reported() -> None:
    class Calling:
        async def plan(
            self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
        ) -> PlannerStep:
            if not any(m["role"] == "tool" for m in messages):
                return PlannerStep(None, (Proposal("wiki__search_pages", {}),))
            return PlannerStep("30 Tage.", ())

    class Facts(Reader):
        async def read_text(self, task: str, text: str) -> dict[str, Any]:
            return {"facts": [text], "steers_assistant": False}

    async def active(action: str) -> frozenset[str]:
        return frozenset()

    cfg = AssistantConfig(
        assistant="vera",
        name="Vera",
        principal=ANNA,
        own_id=BOT,
        roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"}), BEN: frozenset({"staff"})},
        tools=frozenset({"mail_unread"}),
        persons={BEN: "p-ben"},
    )
    remote = Remote()
    runtime = Runtime(
        cfg,
        Calling(),
        Facts(),
        Workspace(),
        lambda k, f: None,
        stops=active,
        routes=Routes(),
        platform=remote,
    )
    guest = "@guest:example.test"
    asyncio.run(
        runtime.turn(
            *decode_event(ev("Vera, Urlaub?", room="!g", mid="$7", members=(ANNA, BEN, BOT, guest)))
        )
    )
    assert remote.rooms == [RoomContext("group", ("p-ben", placeholder(guest)), 3)]


@pytest.mark.req("AR-15", "AR-02")
def test_the_code_of_an_error_goes_with_its_text_to_the_channel() -> None:
    """ASS-46: the web window shows the code's message of pattern 8 instead of the text."""
    inbox = Inbox(ev("Hallo"))
    sender = Sender()

    async def turn(
        e: ChannelEvent,
        members: tuple[str, ...],
        dm: DirectRoom | None,
        /,
        *,
        room_memory: tuple[str, ...] = (),
    ) -> TurnResult:
        del members, dm, room_memory
        return TurnResult(
            outgoing=[
                Outgoing(e.room, "Das heutige Modellbudget ist aufgebraucht.", "k1", "X-1"),
                Outgoing(e.room, "Guten Tag.", "k2"),
            ]
        )

    w = Worker(inbox, turn, sender, lambda k, f: None)
    asyncio.run(w.drain())
    assert sender.codes == ["X-1", ""]


@pytest.mark.req("FA-54", "NF-05")
def test_room_memory_of_the_event_reaches_only_the_model_request_of_that_room() -> None:
    planner = Scripted()
    runtime, _ = shared_runtime(planner, MemoryShared())
    inbox = Inbox()
    w = Worker(inbox, runtime.turn, Sender(), lambda k, f: None)
    room = "room:" + "a" * 32
    e = ChannelEvent(
        "web", room, ANNA, ANNA, "message", "$r1", "Vera, wann ist die Abnahme?", direct=False
    )
    group = encode_event(
        e,
        source="assist-web",
        members=(ANNA, BEN, BOT),
        dm=DirectRoom("!dm", (ANNA, BOT)),
        memory=("Abnahme Freitag 10 Uhr",),
    )
    asyncio.run(w.process(group))
    assert "Abnahme Freitag 10 Uhr" in planner.systems[-1]
    # The same entry sent along with a direct question is never used (ASS-26-A2).
    d = ChannelEvent(
        "web", "!dm", ANNA, ANNA, "message", "$r2", "Wann ist die Abnahme?", direct=True
    )
    direct = encode_event(
        d,
        source="assist-web",
        members=(ANNA, BOT),
        dm=DirectRoom("!dm", (ANNA, BOT)),
        memory=("Abnahme Freitag 10 Uhr",),
    )
    asyncio.run(w.process(direct))
    assert "Abnahme Freitag 10 Uhr" not in planner.systems[-1]


@pytest.mark.req("FA-52", "FA-61")
def test_a_wish_for_a_window_room_leaves_the_worker_as_a_send_with_its_action() -> None:
    def wish() -> Scripted:
        return Scripted(
            PlannerStep(None, (Proposal(MEMORY_TOOL, {"text": "Abnahme Freitag"}),)),
            PlannerStep("Festgehalten.", ()),
        )

    room = "room:" + "a" * 32
    for target, members, offered in (
        (room, (ANNA, BEN, BOT), True),
        # A group room of another channel has no room memory of the window.
        ("!group", (ANNA, BEN, BOT), False),
    ):
        runtime, _ = shared_runtime(wish(), MemoryShared())
        sender = Sender()
        w = Worker(Inbox(), runtime.turn, sender, lambda k, f: None)
        e = ChannelEvent(
            "web", target, ANNA, ANNA, "message", "$w1", "Vera, halte fest", direct=False
        )
        dm = DirectRoom("!dm", (ANNA, BOT))
        asyncio.run(w.process(encode_event(e, source="assist-web", members=members, dm=dm)))
        sent = [(r, a) for (r, _, _), a in zip(sender.sent, sender.actions, strict=True) if a]
        if offered:
            assert sent == [(room, {"kind": "memory", "text": "Abnahme Freitag", "refs": []})]
        else:
            assert sent == []


@pytest.mark.req("FA-61", "SE-10")
def test_a_reminder_wish_leaves_the_worker_only_from_the_persons_own_window() -> None:
    def wish() -> Scripted:
        return Scripted(
            PlannerStep(None, (Proposal(LIST_TOOL, {}),)),
            PlannerStep("Hier.", ()),
        )

    for instance, room, sender_id, offered in (
        ("web", "!dm", ANNA, True),
        # Another channel cannot draw the card; another person's message gets nothing.
        ("matrix", "!dm", ANNA, False),
        ("web", "!dm", BEN, False),
    ):
        runtime, _ = shared_runtime(wish(), MemoryShared())
        sender = Sender()
        w = Worker(Inbox(), runtime.turn, sender, lambda k, f: None)
        e = ChannelEvent(
            instance, room, sender_id, sender_id, "message", "$r1", "Liste", direct=True
        )
        dm = DirectRoom("!dm", (sender_id, BOT))
        source = "assist-web" if instance == "web" else "matrix://dev"
        asyncio.run(w.process(encode_event(e, source=source, members=(sender_id, BOT), dm=dm)))
        sent = [(r, a) for (r, _, _), a in zip(sender.sent, sender.actions, strict=True) if a]
        if offered:
            assert sent == [("!dm", {"kind": "reminder_list", "lang": "de"})]
        else:
            assert sent == []


@pytest.mark.req("AR-15", "NF-09")
@pytest.mark.parametrize("direct", [True, False])
def test_a_failed_step_gives_the_person_an_answer_and_a_room_none(direct: bool) -> None:
    async def turn(*_: Any, **__: Any) -> Any:
        raise PermissionError("permission denied for function memory_correct")

    journal: list[Any] = []
    inbox, sender = Inbox(ev("Ändern: neu", room="!dm" if direct else "!g")), Sender()
    asyncio.run(Worker(inbox, turn, sender, lambda k, f: journal.append((k, f))).drain())
    assert ("worker.failed", {"error": "PermissionError"}) in journal
    if direct:
        [(_, text, key)] = sender.sent
        assert sender.codes == ["ASSIST-TURN-FAILED"] and key.startswith("failed-")
        # No text of the error, and a hint to look before trying again.
        assert "permission" not in text and "Prüfen Sie" in text
        assert sender.typing_off == []
    else:
        assert sender.sent == [] and len(sender.typing_off) == 1
    assert len(inbox.done_keys) == 1


@pytest.mark.req("AR-15", "FA-73")
def test_a_failed_step_says_nothing_under_a_stop_or_when_the_channel_fails() -> None:
    async def turn(*_: Any, **__: Any) -> Any:
        raise ValueError("no")

    async def stopped() -> bool:
        return True

    inbox, sender = Inbox(ev("Hallo")), Sender()
    asyncio.run(Worker(inbox, turn, sender, lambda k, f: None, silenced=stopped).drain())
    assert sender.sent == [] and len(sender.typing_off) == 1

    class Down(Sender):
        async def send(self, *_: Any, **__: Any) -> SendOutcome:
            raise ConnectionError("down")

    inbox = Inbox(ev("Hallo"))
    asyncio.run(Worker(inbox, turn, Down(), lambda k, f: None).drain())
    assert len(inbox.done_keys) == 1
