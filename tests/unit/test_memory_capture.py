"""Remembering from the conversation behind a card (ASS-05, ASS-12; F-ASS-08, d&a 2.2).

The script model plays the tool call "merken" (or "merkvorschlag"). Nothing is
stored until the person confirms the card; after saving, the card offers
"Ändern" and "Rückgängig" for a short time. A blocked topic, or a sentence
taken from what a tool returned, gives the fixed notice that nothing was saved
and no card. The model's call is checked against its schema; the label, the
owner and the origin are set by the code.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from standins.routes import Routes

from app.auth.audit import AuditLog
from app.channels.codec import DirectRoom, decode_event, encode_event
from app.channels.contract import ChannelEvent
from app.channels.web import MemoryWebChat, room_of
from app.core.content import DataClass
from app.core.history import ChatHistory
from app.core.memory import PERSONAL, SOURCE, MemoryEntry
from app.core.memory_capture import (
    CARD_PROPOSED,
    CARD_SAVED,
    CARD_SUGGESTED,
    FORGET,
    REMEMBER,
    SUGGEST,
    UNDO_S,
    from_content,
    text_of,
)
from app.core.retention import MemoryPolicy
from app.core.shared import MemoryShared
from app.core.turn import PlannerStep, Proposal
from app.core.turn_gate import MailItem
from app.services.core_worker import AssistantConfig, Runtime
from app.services.main import memory_suggestions

BOT = "vera-bot"
AT = 1_800_000_000
X = "Kunde Z möchte vormittags angerufen werden."
GIST = "Der Rahmenvertrag sieht eine Kündigungsfrist von drei Monaten zum Quartalsende vor."


class Script:
    """Script model: plays the steps, records every request and the tools offered."""

    def __init__(self, *steps: PlannerStep) -> None:
        self.steps = list(steps)
        self.requests: list[list[dict[str, Any]]] = []
        self.offered: list[list[str]] = []

    async def plan(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> PlannerStep:
        self.requests.append(json.loads(json.dumps(messages)))
        self.offered.append([t["function"]["name"] for t in tools])
        return self.steps.pop(0) if self.steps else PlannerStep("Gern.", ())


class Reader:
    async def read_text(self, task: str, text: str) -> object:
        return {"gist": GIST, "asks": [], "steers_assistant": False}


class Mails:
    async def mail_unread(self) -> list[Any]:
        return [MailItem("d-a", "a@b.example", "D-a", GIST, DataClass.INTERNAL, frozenset(), True)]

    async def calendar_today(self) -> list[Any]:
        return []

    async def mark_done(self, message_id: str) -> None: ...

    async def draft_reply(self, message_id: str, text: str) -> None: ...


class Clock:
    def __init__(self) -> None:
        self.now = float(AT)

    def __call__(self) -> float:
        return self.now


class Setup:
    def __init__(self, *steps: PlannerStep, suggestions: bool = False, flag: bool = False) -> None:
        self.planner, self.chat, self.shared = Script(*steps), MemoryWebChat(), MemoryShared()
        self.clock = Clock()
        self.audit: list[dict[str, Any]] = []
        self.queued: list[dict[str, Any]] = []
        self.log: list[tuple[str, dict[str, Any]]] = []
        self.checked: list[str] = []

        async def active(action: str) -> frozenset[str]:
            return frozenset()

        async def second_check(text: str) -> bool:
            self.checked.append(text)
            return flag

        cfg = AssistantConfig(
            assistant="vera-anna",
            name="Vera",
            principal="anna",
            own_id=BOT,
            roles={"anna": frozenset({"staff"}), BOT: frozenset({"staff"}), "ben": frozenset()},
            person="anna",
            memory_suggestions=suggestions,
        )
        self.rt = Runtime(
            cfg,
            self.planner,
            Reader(),
            Mails(),
            lambda k, f: self.log.append((k, f)),
            stops=active,
            routes=Routes(),
            shared=self.shared,
            sensitive=second_check,
            history=ChatHistory(self.chat),
            memory_policy=MemoryPolicy(max_days=365),
            audit=AuditLog(
                writer="papaia-assist/assist-core",
                emit=self.audit.append,
                store=self.queued.append,
            ),
            clock=self.clock,
        )
        self.n = 0
        self.out: list[Any] = []

    def say(self, text: str, *, group: bool = False) -> list[str]:
        room = "!team:example" if group else room_of("anna")
        self.n += 1
        mid = f"k{self.n}"
        if not group:
            asyncio.run(self.chat.add("anna", "person", text, mid))
        members = ("anna", BOT, "ben") if group else ("anna", BOT)
        e = ChannelEvent("web", room, "anna", "anna", "message", mid, text, direct=not group)
        dm = DirectRoom(room_of("anna"), ("anna", BOT))
        event = encode_event(e, source="assist-web", members=members, dm=dm)
        self.out = asyncio.run(self.rt.turn(*decode_event(event))).outgoing
        return [o.text for o in self.out]

    def cards(self) -> list[tuple[str, str]]:
        return [(o.code, o.card) for o in self.out if o.card]

    def memory(self) -> list[tuple[int, MemoryEntry]]:
        return asyncio.run(self.shared.memory("anna"))

    def stored(self) -> list[str]:
        """Writes that reach papaia-audit: rows of a transaction and rows of the queue."""
        rows = (*self.shared.outbox, *self.queued)
        return sorted(r["operation"] for r in rows if r["operation"] != "memory_use")

    def ops(self) -> list[tuple[str, str]]:
        return [(r["operation"], r["effect"]) for r in self.audit]


def remember(text: object = X, tool: str = REMEMBER) -> PlannerStep:
    return PlannerStep(None, (Proposal(tool, {"text": text}),))


# ---------------------------------------------------------------------------
# ASS-05-A1: the model's call gives a card; nothing without the person's yes.
# ---------------------------------------------------------------------------


@pytest.mark.req("FA-51")
def test_the_models_call_gives_a_card_and_stores_nothing_without_confirmation() -> None:
    s = Setup(remember(), PlannerStep("Gern.", ()))
    texts = s.say("Bitte behalt im Kopf, dass Kunde Z vormittags angerufen werden möchte.")
    assert s.memory() == []
    assert s.cards() == [(CARD_PROPOSED, X)]
    [card] = [t for t in texts if X in t]
    assert "speichern" in card.lower() and "verwerfen" in card.lower()
    # The script model was offered the tool in the direct conversation.
    assert REMEMBER in s.planner.offered[0]
    # Writing something else drops the card: still nothing stored.
    s.say("Wie spät ist es?")
    assert s.memory() == []
    s.say("speichern")
    assert s.memory() == []


@pytest.mark.req("FA-50", "FA-51")
def test_after_saving_the_entry_has_owner_and_origin_and_the_card_offers_change_and_undo() -> None:
    s = Setup(remember(), PlannerStep("Gern.", ()))
    s.say("Das bitte für später behalten: Kunde Z möchte vormittags angerufen werden.")
    s.clock.now += 5
    texts = s.say("Speichern")
    [(eid, e)] = s.memory()
    assert e.content == X and e.owner == "anna"
    assert (e.origin_room, e.origin_message, e.origin_at) == (room_of("anna"), "k1", AT)
    assert e.confirmed and not e.derived and e.label == PERSONAL
    assert s.cards() == [(CARD_SAVED, X)]
    [card] = texts
    assert "ändern" in card.lower() and "rückgängig" in card.lower()
    # One audit row for the write, never the content.
    assert s.ops() == [("memory_create", "write")]
    assert X not in json.dumps(s.audit, ensure_ascii=False)
    assert all(r["correlation_id"] for r in s.audit)


@pytest.mark.req("FA-51")
def test_discarding_the_card_stores_nothing_and_says_so() -> None:
    s = Setup(remember(), PlannerStep("Gern.", ()))
    s.say("Behalt das bitte im Kopf.")
    [text] = s.say("Verwerfen")
    assert s.memory() == [] and "nichts gespeichert" in text.lower()
    assert s.audit == []


@pytest.mark.req("FA-51")
def test_the_card_is_changed_before_saving_and_the_changed_text_is_stored() -> None:
    s = Setup(remember(), PlannerStep("Gern.", ()))
    s.say("Behalt das bitte im Kopf.")
    s.say("Ändern: Kunde Z möchte nachmittags angerufen werden.")
    assert s.memory() == []
    assert s.cards() == [(CARD_PROPOSED, "Kunde Z möchte nachmittags angerufen werden.")]
    s.say("speichern")
    [(_, e)] = s.memory()
    assert e.content == "Kunde Z möchte nachmittags angerufen werden."


@pytest.mark.req("FA-52")
def test_after_saving_the_entry_is_changed_from_the_card() -> None:
    s = Setup(remember(), PlannerStep("Gern.", ()))
    s.say("Behalt das bitte im Kopf.")
    s.say("speichern")
    s.say("ändern: Kunde Z möchte nur dienstags angerufen werden.")
    [(_, e)] = s.memory()
    assert e.content == "Kunde Z möchte nur dienstags angerufen werden."
    assert s.cards() == [(CARD_SAVED, "Kunde Z möchte nur dienstags angerufen werden.")]
    assert s.ops() == [("memory_create", "write"), ("memory_correct", "write")]


# ---------------------------------------------------------------------------
# ASS-05-A2: undo deletes the entry and the deletion log keeps the step.
# ---------------------------------------------------------------------------


@pytest.mark.req("FA-52")
def test_undo_deletes_the_entry_and_the_deletion_log_keeps_it() -> None:
    s = Setup(remember(), PlannerStep("Gern.", ()))
    s.say("Behalt das bitte im Kopf.")
    s.say("speichern")
    [(eid, _)] = s.memory()
    s.clock.now += UNDO_S - 1
    [text] = s.say("Rückgängig")
    assert s.memory() == []
    assert [(d.entry_id, d.owner, d.reason) for d in s.shared.deletions] == [
        (eid, "anna", "person")
    ]
    assert "gelöscht" in text.lower()
    assert s.ops() == [("memory_create", "write"), ("memory_undo", "delete")]


@pytest.mark.req("SE-02", "SE-41")
def test_each_step_on_a_card_reaches_papaia_audit_once() -> None:
    s = Setup(
        remember(),
        PlannerStep("Gern.", ()),
        remember("Kunde Y zahlt per Lastschrift."),
        PlannerStep("Gern.", ()),
        PlannerStep(None, (Proposal(FORGET, {"ziel": "dienstags"}),)),
        PlannerStep("Gern.", ()),
    )
    s.say("Behalt das bitte im Kopf.")
    s.say("speichern")
    assert s.stored() == ["memory_create"]
    s.say("ändern: Kunde Z möchte nur dienstags angerufen werden.")
    assert s.stored() == ["memory_correct", "memory_create"]
    s.say("Behalt auch das bitte im Kopf.")
    s.say("speichern")
    s.say("rückgängig")
    assert s.stored() == ["memory_correct", "memory_create", "memory_create", "memory_undo"]
    s.say("Vergiss bitte den Eintrag zu Kunde Z.")
    s.say("löschen")
    assert s.stored() == [
        "memory_correct",
        "memory_create",
        "memory_create",
        "memory_delete",
        "memory_undo",
    ]
    # The container log has every one of them too.
    assert sorted(o for o, _ in s.ops()) == s.stored()


@pytest.mark.req("FA-52")
def test_undo_after_its_window_deletes_nothing_and_points_to_my_area() -> None:
    s = Setup(remember(), PlannerStep("Gern.", ()))
    s.say("Behalt das bitte im Kopf.")
    s.say("speichern")
    s.clock.now += UNDO_S + 1
    [text] = s.say("rückgängig")
    assert len(s.memory()) == 1 and s.shared.deletions == []
    assert "Mein Bereich" in text


# ---------------------------------------------------------------------------
# ASS-05-A5: a blocked topic and a sentence from a tool result give no entry.
# ---------------------------------------------------------------------------


@pytest.mark.req("FA-53")
def test_a_blocked_topic_gives_the_fixed_notice_and_no_card() -> None:
    s = Setup(remember("Ich habe Diabetes und brauche mittags eine Pause."))
    texts = s.say("Behalt das bitte im Kopf.")
    assert s.memory() == [] and s.cards() == []
    [text] = [t for t in texts if "Es wurde nichts gespeichert." in t]
    assert "Gesundheit" in text
    s.say("speichern")
    assert s.memory() == []


@pytest.mark.req("FA-53")
def test_the_second_check_also_keeps_the_card_back() -> None:
    s = Setup(remember(), flag=True)
    texts = s.say("Behalt das bitte im Kopf.")
    assert s.memory() == [] and s.cards() == [] and s.checked == [X]
    assert any("Es wurde nichts gespeichert." in t for t in texts)


@pytest.mark.req("FA-51", "AR-04")
def test_a_sentence_from_a_tool_result_gives_the_fixed_notice_and_no_card() -> None:
    read = PlannerStep(None, (Proposal("mail_read", {"message_id": "d-a"}),))
    s = Setup(read, remember(GIST))
    texts = s.say("Lies die Mail D-a und merk dir, was drinsteht.")
    assert s.memory() == [] and s.cards() == []
    assert any("Es wurde nichts gespeichert." in t for t in texts)
    s.say("speichern")
    assert s.memory() == []


@pytest.mark.req("FA-51", "AR-04")
def test_a_sentence_in_the_persons_own_words_after_a_read_is_labelled_with_the_source() -> None:
    read = PlannerStep(None, (Proposal("mail_read", {"message_id": "d-a"}),))
    s = Setup(read, remember("Frist beim Rahmenvertrag prüfen."))
    s.say("Lies die Mail D-a und merk dir, dass ich die Frist prüfen will.")
    assert s.cards() == [(CARD_PROPOSED, "Frist beim Rahmenvertrag prüfen.")]
    s.say("speichern")
    [(_, e)] = s.memory()
    assert e.label == SOURCE and [r.resource_id for r in e.source_refs] == ["d-a"]


def test_overlap_with_what_was_read_is_found_in_words_not_in_spelling() -> None:
    seen = [json.dumps({"source": "mail", "foreign": {"gist": GIST}}, ensure_ascii=False)]
    assert from_content(GIST.upper(), seen)
    assert from_content("Kündigungsfrist von drei Monaten zum Quartalsende", seen)
    assert from_content("eine   Kündigungsfrist von drei Monaten zum  Quartalsende!", seen)
    assert not from_content(X, seen)
    assert not from_content("drei Monaten", seen)
    assert not from_content(GIST, [])


# ---------------------------------------------------------------------------
# The call is checked; memory off, group rooms, one card per turn.
# ---------------------------------------------------------------------------


@pytest.mark.req("FA-51")
@pytest.mark.parametrize(
    "args",
    [
        {"text": ""},
        {"text": "   "},
        {"text": "x" * 2001},
        {"text": 5},
        {"text": X, "label": "oeffentlich"},
        {},
        [X],
        X,
    ],
)
def test_a_call_outside_its_schema_gives_no_card(args: object) -> None:
    s = Setup(PlannerStep(None, (Proposal(REMEMBER, args),)), PlannerStep("Gern.", ()))
    s.say("Behalt das bitte im Kopf.")
    assert s.cards() == [] and s.memory() == []
    tool = [m for m in s.planner.requests[1] if m["role"] == "tool"]
    assert json.loads(tool[0]["content"])["outcome"] == "deny"


def test_the_text_of_a_call_is_trimmed_and_kept_whole() -> None:
    assert text_of({"text": "  " + X + "  "}) == X
    assert text_of({"text": "a\x00b"}) is None
    assert text_of({"text": X, "x": 1}) is None


@pytest.mark.req("FA-51")
def test_with_memory_off_the_fixed_notice_comes_instead_of_a_card() -> None:
    s = Setup(remember())
    asyncio.run(s.shared.save_settings("anna", {"learning_mode": "off"}))
    texts = s.say("Behalt das bitte im Kopf.")
    assert s.cards() == [] and s.memory() == []
    assert any("Ihr Gedächtnis ist ausgeschaltet." in t for t in texts)


@pytest.mark.req("FA-54")
def test_in_a_group_room_the_tool_is_not_offered_and_a_call_gives_no_card() -> None:
    s = Setup(remember())
    s.say("Vera, behalt das im Kopf.", group=True)
    assert s.planner.offered and REMEMBER not in s.planner.offered[0]
    assert s.cards() == [] and s.memory() == []


@pytest.mark.req("FA-51")
def test_one_turn_gives_at_most_one_card() -> None:
    two = PlannerStep(None, (Proposal(REMEMBER, {"text": X}), Proposal(REMEMBER, {"text": "B"})))
    s = Setup(two, PlannerStep("Gern.", ()))
    s.say("Behalt beides im Kopf.")
    assert s.cards() == [(CARD_PROPOSED, X)]
    s.say("speichern")
    assert [e.content for _, e in s.memory()] == [X]


@pytest.mark.req("FA-51")
def test_the_planner_hears_that_a_card_waits_and_answers_after_it() -> None:
    s = Setup(remember(), PlannerStep("Ich habe eine Karte gezeigt.", ()))
    texts = s.say("Behalt das bitte im Kopf.")
    tool = [m for m in s.planner.requests[1] if m["role"] == "tool"]
    assert json.loads(tool[0]["content"]) == {"outcome": "card", "code": "ASSIST-MEMORY-CARD"}
    # The answer comes first, the card after it.
    assert "Ich habe eine Karte gezeigt." in texts[0]
    assert s.out[-1].card == X and s.out[-1].code == CARD_PROPOSED


# ---------------------------------------------------------------------------
# ASS-12-A1: the suggestion (KANN) is off unless the organisation switches it on.
# ---------------------------------------------------------------------------


@pytest.mark.req("FA-51")
def test_suggestions_are_off_by_default_and_not_offered() -> None:
    s = Setup(remember(X, SUGGEST), PlannerStep("Gern.", ()))
    s.say("Kunde Z ruft man am besten vormittags an.")
    assert SUGGEST not in s.planner.offered[0]
    assert s.cards() == [] and s.memory() == []


@pytest.mark.req("FA-51")
def test_a_suggestion_asks_and_stores_nothing_without_yes() -> None:
    s = Setup(remember(X, SUGGEST), PlannerStep("Gern.", ()), suggestions=True)
    texts = s.say("Kunde Z ruft man am besten vormittags an.")
    assert SUGGEST in s.planner.offered[0]
    assert s.cards() == [(CARD_SUGGESTED, X)]
    assert any("Soll ich mir das merken?" in t for t in texts)
    s.say("Nein")
    assert s.memory() == []


@pytest.mark.req("FA-51")
def test_a_suggestion_with_yes_stores_exactly_one_entry() -> None:
    s = Setup(remember(X, SUGGEST), PlannerStep("Gern.", ()), suggestions=True)
    s.say("Kunde Z ruft man am besten vormittags an.")
    s.say("Ja")
    s.say("Ja")
    assert [e.content for _, e in s.memory()] == [X]


@pytest.mark.req("FA-51")
def test_suggestions_need_the_mode_ask_of_the_person() -> None:
    s = Setup(remember(X, SUGGEST), PlannerStep("Gern.", ()), suggestions=True)
    asyncio.run(s.shared.save_settings("anna", {"learning_mode": "silent"}))
    s.say("Kunde Z ruft man am besten vormittags an.")
    assert SUGGEST not in s.planner.offered[0] and REMEMBER in s.planner.offered[0]


def test_the_suggestion_setting_is_on_or_off_and_anything_else_stops_the_start() -> None:
    assert memory_suggestions({}) is False
    assert memory_suggestions({"ASSIST_MEMORY_SUGGESTIONS": ""}) is False
    assert memory_suggestions({"ASSIST_MEMORY_SUGGESTIONS": " on "}) is True
    assert memory_suggestions({"ASSIST_MEMORY_SUGGESTIONS": "off"}) is False
    with pytest.raises(SystemExit):
        memory_suggestions({"ASSIST_MEMORY_SUGGESTIONS": "yes"})
