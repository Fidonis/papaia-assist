"""Remembering after a tool was used, in the order a person does it (ADR 0042, ADR 0046).

A tool of a platform server answers, the person has something remembered, writes on,
changes the entry, deletes it. The catalog names no resource for this tool, so its result
is known by its call alone (`is_resource`): no server can say whether the person may still see
it. Such an entry is kept, never used, never blocked, and the card says so.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from standins.routes import Routes
from unit.test_memory_runtime import BOT, Clock, Mails, Script, SourceCheck

from app.auth.audit import AuditLog
from app.channels.codec import DirectRoom, decode_event, encode_event
from app.channels.contract import ChannelEvent
from app.channels.web import MemoryWebChat, room_of
from app.core.content import DataClass
from app.core.history import ChatHistory
from app.core.memory import ACTIVE, BLOCKED, PERSONAL, SOURCE, MemoryEntry, SourceRef, is_resource
from app.core.memory_capture import CARD_DELETE, CARD_SAVED, FORGET, LOCKED, REMEMBER, UNCHECKED
from app.core.platform_tools import PlatformTool
from app.core.shared import MemoryShared
from app.core.turn import PlannerStep, Proposal
from app.ops.erasure import PERSON_REQUEST
from app.services.core_worker import AssistantConfig, Runtime

FIND = PlatformTool(
    server="flow-use",
    tool="find_workflows",
    description="Find a workflow.",
    schema={"type": "object", "additionalProperties": False, "properties": {}},
    pin="sha256:f1",
    data_class=DataClass.INTERNAL,
)
DOC = PlatformTool(
    server="docs",
    tool="get_page",
    description="Read a page.",
    schema={
        "type": "object",
        "additionalProperties": False,
        "required": ["page"],
        "properties": {"page": {"type": "string"}},
    },
    pin="sha256:d1",
    data_class=DataClass.INTERNAL,
    resource_type="page",
    resource_field="page",
)
CALL = SourceRef("flow-use", "find_workflows", "flow-use.find_workflows.1", DataClass.INTERNAL)
FACT = "Rechnungen gebe ich freitags frei."


class Reader:
    async def read_text(self, task: str, text: str) -> object:
        return {"facts": ["Freigabe Rechnung"], "steers_assistant": False}


class Tools:
    async def offered(self) -> list[PlatformTool]:
        return [FIND, DOC]

    async def call(
        self, tool: PlatformTool, args: dict[str, Any], room: Any = None, *, question: Any = None
    ) -> Mapping[str, Any]:
        return {"text": "Freigabe Rechnung", "truncated": False, "data_class": "internal"}

    async def prepare(self, tool: PlatformTool, args: dict[str, Any]) -> Mapping[str, Any]:
        raise AssertionError("no writing tool here")

    async def confirm(self, card: str) -> Mapping[str, Any]:
        raise AssertionError("no writing tool here")


class Journal:
    """The erasure journal: each line, and whether the entry was still there then."""

    def __init__(self, shared: MemoryShared) -> None:
        self.shared = shared
        self.lines: list[tuple[str, int, str, bool]] = []
        self.off = False

    async def memory(self, person: str, entry_id: int, *, reason: str) -> None:
        if self.off:
            raise RuntimeError("no line")
        there = any(i == entry_id for i, _ in await self.shared.memory(person))
        self.lines.append((person, entry_id, reason, there))

    async def memory_all(self, person: str, *, reason: str) -> None: ...

    async def reminders_all(self, person: str, *, reason: str) -> None: ...


class Setup:
    def __init__(self, *steps: PlannerStep) -> None:
        self.planner, self.chat, self.shared = Script(*steps), MemoryWebChat(), MemoryShared()
        self.check, self.clock = SourceCheck(), Clock()
        self.journal = Journal(self.shared)
        self.queued: list[dict[str, Any]] = []
        self.out: list[Any] = []
        self.n = 0

        async def no_stop(action: str) -> frozenset[str]:
            return frozenset()

        async def harmless(text: str) -> bool:
            return False

        self.rt = Runtime(
            AssistantConfig(
                assistant="vera-anna",
                name="Vera",
                principal="anna",
                own_id=BOT,
                roles={"anna": frozenset({"staff"}), BOT: frozenset({"staff"})},
                person="anna",
            ),
            self.planner,
            Reader(),
            Mails(),
            lambda k, f: None,
            stops=no_stop,
            routes=Routes(),
            shared=self.shared,
            sensitive=harmless,
            history=ChatHistory(self.chat),
            audit=AuditLog(
                writer="papaia-assist/assist-core",
                emit=lambda row: None,
                store=self.queued.append,
            ),
            clock=self.clock,
            source_check=self.check,
            platform=Tools(),
            erasure=self.journal,
        )

    def say(self, text: str) -> list[str]:
        self.n += 1
        mid, room = f"k{self.n}", room_of("anna")
        asyncio.run(self.chat.add("anna", "person", text, mid))
        e = ChannelEvent("web", room, "anna", "anna", "message", mid, text, direct=True)
        dm = DirectRoom(room, ("anna", BOT))
        event = encode_event(e, source="assist-web", members=("anna", BOT), dm=dm)
        self.out = asyncio.run(self.rt.turn(*decode_event(event))).outgoing
        for o in self.out:
            if o.card:
                asyncio.run(self.chat.add("anna", "card", o.text, o.key))
            else:
                asyncio.run(self.chat.add("anna", "assistant", o.text, o.key))
        return [o.text for o in self.out]

    def clear(self) -> None:
        """ "Delete conversation" as assist-api does it (`POST /chat/clear`)."""
        asyncio.run(self.chat.clear("anna"))
        asyncio.run(self.shared.clear_sources("anna", room_of("anna")))

    @property
    def card(self) -> tuple[str, str, str]:
        [o] = [o for o in self.out if o.card]
        return o.code, o.card, o.label

    def entries(self) -> list[tuple[int, MemoryEntry]]:
        return asyncio.run(self.shared.memory("anna"))

    def rows(self) -> list[str]:
        """The rows of the writes that reach papaia-audit, in their order per way."""
        rows = (*self.shared.outbox, *self.queued)
        return [r["operation"] for r in rows if r["operation"] != "memory_use"]

    def log(self) -> list[tuple[str, str]]:
        lines = asyncio.run(self.shared.memory_log("anna"))
        return [(ln.operation, ln.entry) for ln in reversed(lines) if ln.operation != "used"]


def use(tool: PlatformTool = FIND, **args: Any) -> PlannerStep:
    return PlannerStep(None, (Proposal(tool.name, args),))


def remember(text: str = FACT) -> PlannerStep:
    return PlannerStep(None, (Proposal(REMEMBER, {"text": text}),))


DONE = PlannerStep("Gern.", ())


@pytest.mark.req("FA-50", "FA-54", "SE-41")
def test_tool_then_remember_next_turn_change_and_delete() -> None:
    s = Setup(use(), DONE, remember(), DONE)
    s.say("Welche Abläufe gibt es?")
    s.say("Behalt bitte im Kopf, dass ich Rechnungen freitags freigebe.")
    assert s.card[1:] == (FACT, UNCHECKED)
    [said] = s.say("Speichern")
    [(eid, e)] = s.entries()
    assert (e.label, e.source_refs, e.state) == (SOURCE, (CALL,), ACTIVE)
    # The card is honest: kept, not used, why, and the way that works.
    assert s.card == (CARD_SAVED, FACT, UNCHECKED)
    assert said.startswith("Gespeichert, aber nicht genutzt.")
    assert "Quelle" in said and "‚Merken‘" in said
    # "Ändern" works from the card, and the entry stays what it is.
    s.say("Ändern: Rechnungen gebe ich donnerstags frei.")
    assert s.card == (CARD_SAVED, "Rechnungen gebe ich donnerstags frei.", UNCHECKED)
    # The next turns: nobody is asked about the call, nothing is blocked, nothing is used.
    for text in ("Was steht an?", "Und morgen?"):
        s.clock.now += 120
        s.say(text)
        assert "donnerstags" not in s.planner.requests[-1][0]["content"]
    [(_, e)] = s.entries()
    assert e.state == ACTIVE and s.check.calls == []
    # A sentence deletes it.
    s.planner.steps = [PlannerStep(None, (Proposal(FORGET, {"ziel": "donnerstags"}),)), DONE]
    s.say("Vergiss den Eintrag zu den Rechnungen.")
    assert s.card == (CARD_DELETE, "Rechnungen gebe ich donnerstags frei.", UNCHECKED)
    s.say("Löschen")
    assert s.entries() == []
    assert s.rows() == ["memory_create", "memory_correct", "memory_delete"]
    assert s.log() == [("created", str(eid)), ("changed", str(eid)), ("deleted", str(eid))]
    assert s.journal.lines == [("anna", eid, PERSON_REQUEST, True)]


@pytest.mark.req("FA-50", "FA-54")
def test_a_deleted_conversation_labels_no_later_entry() -> None:
    s = Setup(use(), DONE, remember(), DONE)
    s.say("Welche Abläufe gibt es?")
    s.clear()
    s.say("Behalt bitte im Kopf, dass ich Rechnungen freitags freigebe.")
    s.say("Speichern")
    [(_, e)] = s.entries()
    assert (e.label, e.source_refs) == (PERSONAL, ())
    assert s.card == (CARD_SAVED, FACT, PERSONAL)
    s.say("Was steht an?")
    assert FACT in s.planner.requests[-1][0]["content"]


@pytest.mark.req("FA-50", "AR-04")
@pytest.mark.parametrize("change", [False, True])
def test_a_card_from_before_the_deletion_keeps_the_sources_it_was_proposed_with(
    change: bool,
) -> None:
    s = Setup(use(), DONE, remember(), DONE)
    s.say("Welche Abläufe gibt es?")
    s.say("Behalt bitte im Kopf, dass ich Rechnungen freitags freigebe.")
    s.clear()
    if change:
        s.say("Ändern: Rechnungen gebe ich donnerstags frei.")
        assert s.card[2] == UNCHECKED
    s.say("Speichern")
    [(_, e)] = s.entries()
    assert (e.label, e.source_refs) == (SOURCE, (CALL,))


@pytest.mark.req("FA-54")
def test_a_real_source_beside_a_call_is_still_checked_and_may_block() -> None:
    s = Setup(use(), DONE, use(DOC, page="p-1"), DONE, remember(), DONE)
    s.check.visible.add(("docs", "page", "p-1"))
    s.say("Welche Abläufe gibt es?")
    s.say("Lies die Seite p-1.")
    s.say("Behalt bitte im Kopf, dass ich Rechnungen freitags freigebe.")
    s.say("Speichern")
    s.say("Was steht an?")
    # Asked about the page alone; even while she may see it, the entry is not used.
    assert s.check.calls == [("docs", [("page", "p-1")])]
    assert FACT not in s.planner.requests[-1][0]["content"]
    assert [e.state for _, e in s.entries()] == [ACTIVE]
    s.check.visible.clear()
    s.clock.now += 61
    s.say("Und morgen?")
    [(eid, e)] = s.entries()
    assert e.state == BLOCKED
    # A blocked entry can be deleted by a sentence; its text is not shown again.
    s.planner.steps = [PlannerStep(None, (Proposal(FORGET, {"ziel": "freitags"}),)), DONE]
    [said] = [t for t in s.say("Vergiss den Eintrag mit freitags.") if "Löschen" in t]
    assert s.card == (CARD_DELETE, "Gesperrter Eintrag vom 15.01.2027", LOCKED)
    assert FACT not in said
    s.say("Löschen")
    assert s.entries() == [] and s.journal.lines == [("anna", eid, PERSON_REQUEST, True)]
    assert sorted(s.rows()) == ["memory_block", "memory_create", "memory_delete"]


@pytest.mark.req("FA-52", "SE-41")
def test_undo_writes_the_line_of_the_journal_and_of_the_persons_log() -> None:
    s = Setup(remember(), DONE)
    s.say("Behalt bitte im Kopf, dass ich Rechnungen freitags freigebe.")
    s.say("Speichern")
    [(eid, _)] = s.entries()
    s.say("Rückgängig")
    assert s.entries() == []
    assert s.journal.lines == [("anna", eid, PERSON_REQUEST, True)]
    assert s.log() == [("created", str(eid)), ("deleted", str(eid))]
    assert s.rows() == ["memory_create", "memory_undo"]


@pytest.mark.req("FA-52", "SE-41")
@pytest.mark.parametrize("answer", ["Rückgängig", "Löschen"])
def test_without_the_line_of_the_journal_nothing_is_deleted(answer: str) -> None:
    s = Setup(remember(), DONE)
    s.say("Behalt bitte im Kopf, dass ich Rechnungen freitags freigebe.")
    s.say("Speichern")
    if answer == "Löschen":
        s.planner.steps = [PlannerStep(None, (Proposal(FORGET, {"ziel": "freitags"}),)), DONE]
        s.say("Vergiss den Eintrag mit freitags.")
    s.journal.off = True
    with pytest.raises(RuntimeError, match="no line"):
        s.say(answer)
    assert len(s.entries()) == 1 and s.rows() == ["memory_create"]


@pytest.mark.req("FA-54")
def test_only_the_shape_of_a_call_is_a_call() -> None:
    def ref(rid: str, server: str = "docs", kind: str = "page") -> SourceRef:
        return SourceRef(server, kind, rid, DataClass.INTERNAL)

    assert not is_resource(CALL) and not is_resource(ref("docs.page.12"))
    for rid in ("p-1", "docs.page.", "docs.page.x", "docs.page.1.2", "wiki.page.1", "1"):
        assert is_resource(ref(rid)), rid
