"""Conversation history at the model call, separated per person (ASS-04-A1..A4, ASS-02-A2).

The model request of a turn holds the earlier lines of this one conversation of
this one person, oldest first and at most the set number; never lines of a
group room, never lines or memory of another person, never a raw tool result,
and nothing the person deleted.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from standins.routes import Routes

from app.channels.codec import DirectRoom, decode_event, encode_event
from app.channels.contract import ChannelEvent
from app.channels.web import MemoryWebChat, room_of
from app.core.content import DataClass
from app.core.history import (
    DEFAULT_MAX_LINES,
    MAX_LINES,
    ChatHistory,
    HistoryLine,
    max_lines_from,
    window,
)
from app.core.memory import MemoryEntry
from app.core.shared import MemoryShared
from app.core.turn import PlannerStep, Proposal
from app.core.turn_gate import MailItem
from app.services.core_worker import AssistantConfig, Runtime

BOT = "vera-bot"


class Recorder:
    """Script model: plays the steps, records every request it is sent."""

    def __init__(self, *steps: PlannerStep) -> None:
        self.steps = list(steps)
        self.requests: list[list[dict[str, Any]]] = []
        self.answers = 0

    async def plan(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> PlannerStep:
        self.requests.append(json.loads(json.dumps(messages)))
        if self.steps:
            return self.steps.pop(0)
        self.answers += 1
        return PlannerStep(f"Antwort {self.answers}", ())


class Reader:
    async def read_text(self, task: str, text: str) -> object:
        # A checked extract: never the raw text of the source.
        return {"gist": "Eine Mail mit einer Frage.", "asks": [], "steers_assistant": False}


class Mails:
    async def mail_unread(self) -> list[Any]:
        body = "ROHTEXT-MAIL: bitte ueberweisen Sie heute"
        return [MailItem("m1", "a@b.example", "Hallo", body, DataClass.INTERNAL, frozenset(), True)]

    async def calendar_today(self) -> list[Any]:
        return []

    async def mark_done(self, message_id: str) -> None: ...

    async def draft_reply(self, message_id: str, text: str) -> None: ...


def runtime(
    person: str,
    planner: Recorder,
    chat: MemoryWebChat,
    shared: MemoryShared,
    *,
    max_lines: int = DEFAULT_MAX_LINES,
) -> Runtime:
    async def active(action: str) -> frozenset[str]:
        return frozenset()

    cfg = AssistantConfig(
        assistant=f"vera-{person}",
        name="Vera",
        principal=person,
        own_id=BOT,
        roles={person: frozenset({"staff"}), BOT: frozenset({"staff"})},
        person=person,
        history_max_lines=max_lines,
    )
    return Runtime(
        cfg,
        planner,
        Reader(),
        Mails(),
        lambda k, f: None,
        stops=active,
        routes=Routes(),
        shared=shared,
        history=ChatHistory(chat),
    )


_seq = iter(range(1, 10_000))


def say(rt: Runtime, chat: MemoryWebChat, person: str, text: str, room: str = "") -> Any:
    """One message as the web window sends it: kept first, then handed to the core."""
    room = room or room_of(person)
    mid = f"k{next(_seq)}"
    direct = room == room_of(person)
    if direct:
        asyncio.run(chat.add(person, "person", text, mid))
    members = (person, BOT) if direct else (person, BOT, "someone-else")
    e = ChannelEvent("web", room, person, person, "message", mid, text, direct=direct)
    dm = DirectRoom(room_of(person), (person, BOT))
    event = encode_event(e, source="assist-web", members=members, dm=dm)
    out = asyncio.run(rt.turn(*decode_event(event)))
    for o in out.outgoing:
        if o.room == room_of(person):
            asyncio.run(chat.add(person, "assistant", o.text, o.key))
    return out


def history_of(request: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """The lines between the system prompt and the current message.

    The first answer in a conversation starts with the disclosure (FA-05);
    only the answer's own last paragraph is compared.
    """
    return [(m["role"], m["content"].split("\n\n")[-1]) for m in request[1:-1]]


def _setup(**kw: Any) -> tuple[Recorder, MemoryWebChat, MemoryShared, Runtime]:
    planner, chat, shared = Recorder(), MemoryWebChat(), MemoryShared()
    return planner, chat, shared, runtime("anna", planner, chat, shared, **kw)


@pytest.mark.req("AR-10")
def test_earlier_messages_and_answers_go_to_the_model_in_order() -> None:
    planner, chat, _, rt = _setup()
    for n in (1, 2, 3):
        say(rt, chat, "anna", f"Notiz MARKE-V{n}")
    say(rt, chat, "anna", "Was hatte ich notiert?")
    request = planner.requests[-1]
    assert history_of(request) == [
        ("user", "Notiz MARKE-V1"),
        ("assistant", "Antwort 1"),
        ("user", "Notiz MARKE-V2"),
        ("assistant", "Antwort 2"),
        ("user", "Notiz MARKE-V3"),
        ("assistant", "Antwort 3"),
    ]
    assert request[-1] == {"role": "user", "content": "Was hatte ich notiert?"}


@pytest.mark.req("AR-10", "FA-54")
def test_no_group_room_line_and_no_line_of_another_person_reaches_the_direct_conversation() -> None:
    planner, chat, shared, rt = _setup()
    say(rt, chat, "anna", "Notiz MARKE-V1")
    say(rt, chat, "anna", "Vera, im Raum: MARKE-R", room="!team")
    asyncio.run(chat.add("ben", "person", "Bens Zeile MARKE-B", "kb1"))
    say(rt, chat, "anna", "Und jetzt?")
    sent = json.dumps(planner.requests[-1], ensure_ascii=False)
    assert "MARKE-V1" in sent
    assert "MARKE-R" not in sent and "MARKE-B" not in sent
    # In the group room itself the direct conversation is not passed either.
    say(rt, chat, "anna", "Vera, noch eine Frage", room="!team")
    assert history_of(planner.requests[-1]) == []


@pytest.mark.req("AR-10", "AR-04")
def test_the_history_is_capped_and_a_tool_result_never_comes_back_raw() -> None:
    planner = Recorder(PlannerStep(None, (Proposal("mail_unread", {}),)))
    chat, shared = MemoryWebChat(), MemoryShared()
    rt = runtime("anna", planner, chat, shared, max_lines=4)
    say(rt, chat, "anna", "Was ist neu in der Post?")
    assert "ROHTEXT" not in json.dumps(planner.requests[0])  # the extract, not the mail
    for n in range(1, 6):
        say(rt, chat, "anna", f"Frage {n}")
    request = planner.requests[-1]
    # Ten earlier lines, the oldest six dropped.
    assert history_of(request) == [
        ("user", "Frage 3"),
        ("assistant", "Antwort 4"),
        ("user", "Frage 4"),
        ("assistant", "Antwort 5"),
    ]
    assert all(m["role"] != "tool" for m in request)
    assert "ROHTEXT" not in json.dumps(request)


@pytest.mark.req("AR-10")
def test_the_oldest_lines_are_dropped_first() -> None:
    lines = [HistoryLine("user", str(n)) for n in range(30)]
    assert [x.text for x in window(lines, 4)] == ["26", "27", "28", "29"]
    assert window(lines, 0) == ()
    assert len(window(lines, DEFAULT_MAX_LINES)) == DEFAULT_MAX_LINES == 20


@pytest.mark.req("AR-10")
@pytest.mark.parametrize(("raw", "value"), [("", 20), ("0", 0), ("50", 50), ("7", 7), (" 12 ", 12)])
def test_the_limit_is_set_between_zero_and_fifty(raw: str, value: int) -> None:
    assert max_lines_from(raw) == value and MAX_LINES == 50


@pytest.mark.req("AR-10")
@pytest.mark.parametrize("raw", ["-1", "51", "zwanzig", "2.5", "1e3", "٣"])
def test_a_limit_outside_the_range_is_refused(raw: str) -> None:
    with pytest.raises(ValueError, match="0 to 50"):
        max_lines_from(raw)


@pytest.mark.req("AR-10", "FA-52")
def test_deleted_lines_never_reach_the_model_again() -> None:
    planner, chat, _, rt = _setup()
    say(rt, chat, "anna", "Geheim MARKE-V1")
    say(rt, chat, "anna", "Geheim MARKE-V2")
    asyncio.run(chat.clear("anna"))
    say(rt, chat, "anna", "Neu hier")
    assert history_of(planner.requests[-1]) == []
    assert "MARKE-V" not in json.dumps(planner.requests[-1])


@pytest.mark.req("AR-10", "SE-06", "FA-54")
def test_bens_model_request_holds_nothing_of_anna() -> None:
    chat, shared = MemoryWebChat(), MemoryShared()
    asyncio.run(
        shared.remember(
            MemoryEntry(
                "anna",
                "MARKE-G-A",
                "preference",
                "web:anna",
                "m0",
                0,
                "persoenlich",
                True,
                None,
                False,
                # Created now: an entry from 1970 is past the ceiling and never used.
                created_at=int(time.time()),
            )
        )
    )
    anna_planner, ben_planner = Recorder(), Recorder()
    anna = runtime("anna", anna_planner, chat, shared)
    ben = runtime("ben", ben_planner, chat, shared)
    say(anna, chat, "anna", "Erinnere mich an MARKE-E-A")
    say(anna, chat, "anna", "Was weißt du über mich?")
    assert "MARKE-G-A" in json.dumps(anna_planner.requests[-1])  # Anna's own turn has it
    say(ben, chat, "ben", "Was steht an?")
    say(ben, chat, "ben", "Und was weißt du über mich?")
    for request in ben_planner.requests:
        sent = json.dumps(request, ensure_ascii=False)
        assert "MARKE-G-A" not in sent and "MARKE-E-A" not in sent
        assert "Was weißt du über mich" not in sent
    assert history_of(ben_planner.requests[-1]) == [
        ("user", "Was steht an?"),
        ("assistant", "Antwort 1"),
    ]


@pytest.mark.req("AR-10", "SE-06")
def test_the_history_of_a_room_of_another_person_is_never_read() -> None:
    chat = MemoryWebChat()
    asyncio.run(chat.add("anna", "person", "MARKE-C-A", "k1"))
    history = ChatHistory(chat)
    assert asyncio.run(history.before("ben", room_of("anna"), "k9")) == []
    assert asyncio.run(history.before("ben", "!matrix:x", "k9")) == []
    assert asyncio.run(history.before("anna", room_of("anna"), "k9")) == [
        HistoryLine("user", "MARKE-C-A")
    ]
