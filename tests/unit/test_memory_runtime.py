"""Memory in the turn: label from the context, "memory off", group rooms, retention, leavers.

ASS-06-A4: after a source was shown, what the person asks to remember carries
the label `quelle` with the reference to that source; the model has no say.
ASS-11-A1..A4: an expired entry is deleted by the run with reason "expiry";
with memory switched off nothing is stored and no entry reaches the model,
while the entries stay visible; a deactivated account is neither used nor
answered and is erased after the set period with a proof of counts only; a
group room never yields a personal entry.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from standins.routes import Routes

from app.auth.audit import AuditLog
from app.auth.registry_grant import GrantMissingError
from app.channels.codec import DirectRoom, decode_event, encode_event
from app.channels.contract import ChannelEvent
from app.channels.web import MemoryWebChat, room_of
from app.core.content import DataClass
from app.core.history import ChatHistory
from app.core.memory import ACTIVE, BLOCKED, PERSONAL, SOURCE, MemoryEntry, SourceRef
from app.core.platform_tools import ToolError
from app.core.retention import LeaverPolicy, MemoryPolicy
from app.core.shared import ERASED_TABLES, MemoryShared
from app.core.turn import PlannerStep, Proposal
from app.core.turn_gate import MailItem
from app.errors import message
from app.services.core_worker import AssistantConfig, Runtime

BOT = "vera-bot"
AT = 1_800_000_000
DAY = 86_400


class Script:
    """Script model: plays the steps, records every request it is sent."""

    def __init__(self, *steps: PlannerStep) -> None:
        self.steps = list(steps)
        self.requests: list[list[dict[str, Any]]] = []

    async def plan(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> PlannerStep:
        self.requests.append(json.loads(json.dumps(messages)))
        return self.steps.pop(0) if self.steps else PlannerStep("Gern.", ())


class Reader:
    async def read_text(self, task: str, text: str) -> object:
        return {"gist": "Ein Vertrag.", "asks": [], "steers_assistant": False}


class Mails:
    async def mail_unread(self) -> list[Any]:
        body = "MARKE-D-A: Vertragsentwurf"
        return [MailItem("d-a", "a@b.example", "D-a", body, DataClass.INTERNAL, frozenset(), True)]

    async def calendar_today(self) -> list[Any]:
        return []

    async def mark_done(self, message_id: str) -> None: ...

    async def draft_reply(self, message_id: str, text: str) -> None: ...


class SourceCheck:
    """`check_access` of the tool servers for anna, as the gate answers it."""

    def __init__(self, *visible: tuple[str, str, str]) -> None:
        self.visible = set(visible)
        self.calls: list[tuple[str, list[tuple[str, str]]]] = []
        self.down = False

    async def check(self, server: str, resources: list[tuple[str, str]]) -> list[bool]:
        self.calls.append((server, list(resources)))
        if self.down:
            raise ToolError("ASSIST-TOOLS-UNREACHABLE")
        return [(server, kind, rid) in self.visible for kind, rid in resources]


D_A = ("mail", "message", "d-a")


class Clock:
    def __init__(self) -> None:
        self.now = float(AT)

    def __call__(self) -> float:
        return self.now


class Setup:
    def __init__(
        self,
        *steps: PlannerStep,
        leaver_days: int = 30,
        history: bool = True,
        history_max_lines: int = 20,
        max_days: int = 365,
        source_check: SourceCheck | None = None,
        memory_per_step: int = 20,
    ) -> None:
        self.planner, self.chat, self.shared = Script(*steps), MemoryWebChat(), MemoryShared()
        self.clock = Clock()
        self.audit: list[dict[str, Any]] = []
        self.log: list[tuple[str, dict[str, Any]]] = []

        async def active(action: str) -> frozenset[str]:
            return frozenset()

        async def harmless(text: str) -> bool:
            return False

        cfg = AssistantConfig(
            assistant="vera-anna",
            name="Vera",
            principal="anna",
            own_id=BOT,
            roles={"anna": frozenset({"staff"}), BOT: frozenset({"staff"})},
            person="anna",
            history_max_lines=history_max_lines,
            memory_per_step=memory_per_step,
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
            sensitive=harmless,
            # Only the web channel wires the history (main); Matrix, Zulip and
            # Talk run without it.
            history=ChatHistory(self.chat) if history else None,
            memory_policy=MemoryPolicy(max_days=max_days),
            leaver_policy=LeaverPolicy(delete_after_days=leaver_days),
            audit=AuditLog(writer="papaia-assist/assist-core", emit=self.audit.append),
            clock=self.clock,
            source_check=source_check,
        )
        self.n = 0

    def say(self, text: str, room: str = "") -> list[str]:
        room = room or room_of("anna")
        self.n += 1
        mid = f"k{self.n}"
        direct = room == room_of("anna")
        if direct:
            asyncio.run(self.chat.add("anna", "person", text, mid))
        members = ("anna", BOT) if direct else ("anna", BOT, "ben")
        e = ChannelEvent("web", room, "anna", "anna", "message", mid, text, direct=direct)
        dm = DirectRoom(room_of("anna"), ("anna", BOT))
        event = encode_event(e, source="assist-web", members=members, dm=dm)
        out = asyncio.run(self.rt.turn(*decode_event(event)))
        for o in out.outgoing:
            if o.room == room_of("anna"):
                asyncio.run(self.chat.add("anna", "assistant", o.text, o.key))
        return [o.text for o in out.outgoing]

    def remember(self, text: str) -> list[str]:
        """A fixed phrase of remembering and the answer "Speichern" to its card (ASS-47-A1)."""
        return [*self.say(text), *self.say("Speichern")]

    def memory(self) -> list[MemoryEntry]:
        return [m for _, m in asyncio.run(self.shared.memory("anna"))]


def _show_d_a() -> PlannerStep:
    return PlannerStep(None, (Proposal("mail_read", {"message_id": "d-a"}),))


@pytest.mark.req("FA-50", "AR-04")
def test_an_entry_after_a_shown_source_is_labelled_with_that_source() -> None:
    s = Setup(_show_d_a())
    s.say("Zeig mir D-a")
    s.remember("Vera, merk dir: Frist im Vertrag ist der 3.12.")
    [e] = s.memory()
    assert e.label == SOURCE
    assert e.source_refs == (SourceRef("mail", "message", "d-a", DataClass.INTERNAL),)
    assert e.data_class is DataClass.INTERNAL
    # The entry carries the organisation's expiry from its creation.
    assert e.created_at == AT and e.expires_at == AT + 365 * DAY


@pytest.mark.req("FA-50", "AR-04")
def test_without_a_model_history_the_shown_source_still_labels_the_entry() -> None:
    # A channel without history (Matrix, Zulip, Talk): the window of the
    # source marks does not follow the lines sent to the model (ASS-06-A2).
    s = Setup(_show_d_a(), history=False)
    s.say("Zeig mir D-a")
    s.remember("Vera, merk dir: Frist im Vertrag ist der 3.12.")
    [e] = s.memory()
    assert e.label == SOURCE
    assert e.source_refs == (SourceRef("mail", "message", "d-a", DataClass.INTERNAL),)


@pytest.mark.req("FA-50", "AR-04")
def test_with_no_history_lines_the_shown_source_still_labels_the_entry() -> None:
    # ASSIST_HISTORY_MAX_LINES=0 is allowed; the person still saw D-a.
    s = Setup(_show_d_a(), history_max_lines=0)
    s.say("Zeig mir D-a")
    s.remember("Vera, merk dir: Frist im Vertrag ist der 3.12.")
    [e] = s.memory()
    assert e.label == SOURCE
    assert e.source_refs == (SourceRef("mail", "message", "d-a", DataClass.INTERNAL),)


@pytest.mark.req("FA-50")
def test_without_a_source_in_the_context_the_entry_is_personal() -> None:
    s = Setup()
    s.say("Guten Morgen")
    s.remember("Vera, merk dir: Ich mag kurze Antworten.")
    [e] = s.memory()
    assert (e.label, e.source_refs) == (PERSONAL, ())


@pytest.mark.req("FA-50", "FA-54")
def test_a_source_entry_does_not_reach_the_model_until_its_source_is_checked() -> None:
    s = Setup(_show_d_a())
    s.say("Zeig mir D-a")
    s.remember("Vera, merk dir: MARKE-Q Frist ist der 3.12.")
    s.say("Was steht an?")
    # Memory goes only into the system text; the earlier lines are the history.
    assert "MARKE-Q" not in s.planner.requests[-1][0]["content"]


@pytest.mark.req("FA-51", "FA-52")
def test_with_memory_off_nothing_is_stored_and_no_entry_reaches_the_model() -> None:
    s = Setup()
    s.remember("Vera, merk dir: MARKE-G Kaffee schwarz.")
    asyncio.run(s.shared.save_settings("anna", {"learning_mode": "off"}))
    said = s.say("Vera, merk dir: MARKE-H Tee mit Milch.")
    assert said == [message("ASSIST-MEMORY-OFF", "de")]
    assert said[0].startswith("Ihr Gedächtnis ist ausgeschaltet.")
    s.say("Was trinke ich gern?")
    assert "MARKE-G" not in s.planner.requests[-1][0]["content"]
    # Still visible to the person.
    assert [e.content for e in s.memory()] == ["MARKE-G Kaffee schwarz."]


@pytest.mark.req("FA-54")
def test_a_group_room_never_yields_a_personal_entry() -> None:
    s = Setup()
    s.say("Vera, merk dir: Ich mag kurze Antworten.", room="!team")
    assert s.memory() == []


@pytest.mark.req("DS-05")
def test_the_run_deletes_an_expired_entry_with_reason_expiry() -> None:
    s = Setup()
    s.remember("Vera, merk dir: MARKE-G Kaffee schwarz.")
    s.remember("Vera, merk dir: MARKE-K Kurze Antworten.")
    first, _ = asyncio.run(s.shared.memory("anna"))
    asyncio.run(s.shared.remember(_expired(first[1])))
    asyncio.run(s.rt.retention())
    assert {e.content for e in s.memory()} == {
        "MARKE-G Kaffee schwarz.",
        "MARKE-K Kurze Antworten.",
    }
    s.clock.now = AT + 365 * DAY
    asyncio.run(s.rt.retention())
    assert s.memory() == []
    assert [d.reason for d in s.shared.deletions] == ["expiry"] * 3
    [row] = [r for r in s.audit if r["operation"] == "memory_expire"][-1:]
    assert row["effect"] == "delete" and row["detail"] == {
        "objects": ["memory_entries"],
        "count": 2,
    }
    assert "MARKE" not in json.dumps(s.audit)


@pytest.mark.req("DS-05", "SE-03")
@pytest.mark.parametrize("answers", [True, False])
def test_a_leaver_is_erased_once_their_sessions_are_ended_or_after_a_week(answers: bool) -> None:
    s = Setup(leaver_days=14)
    s.remember("Vera, merk dir: MARKE-G Kaffee schwarz.")
    asyncio.run(s.shared.deactivate("anna", AT, channel="anna", assistant="vera-anna"))
    s.clock.now = AT + 14 * DAY
    asked: list[str] = []
    down = [True]

    async def leave(person: str) -> None:
        asked.append(person)
        if down[0]:
            raise GrantMissingError("no", "ASSIST-GRANT-IDP", detail="invalid_client")

    s.rt.leave = leave
    assert asyncio.run(s.rt.retention()) == {} and s.memory()  # held: the next run tries again
    s.clock.now += 6 * DAY
    if answers:
        down[0] = False
    else:
        assert asyncio.run(s.rt.retention()) == {} and s.memory()
        s.clock.now += DAY  # a week: they are left to run out
    assert asyncio.run(s.rt.retention())["memory_entries"] == 1
    assert set(asked) == {"anna"} and s.memory() == []


@pytest.mark.req("DS-05", "FA-54")
def test_a_lowered_ceiling_holds_on_read_before_the_next_run() -> None:
    # Stored under the old ceiling of 36 months, created 400 days ago: the
    # ceiling of 365 days now applies, before any run deletes it (ASS-11-A1).
    s = Setup(max_days=365)
    s.remember("Vera, merk dir: MARKE-ALT Kaffee schwarz.")
    [(eid, e)] = asyncio.run(s.shared.memory("anna"))
    from dataclasses import replace  # noqa: PLC0415

    asyncio.run(s.shared.forget("anna", eid))
    asyncio.run(s.shared.remember(replace(e, created_at=AT - 400 * DAY, expires_at=AT + 695 * DAY)))
    s.say("Was trinke ich gern?")
    assert "MARKE-ALT" not in s.planner.requests[-1][0]["content"]


def _expired(e: MemoryEntry) -> MemoryEntry:
    from dataclasses import replace  # noqa: PLC0415

    return replace(e, content="MARKE-X alt", expires_at=AT - 1)


@pytest.mark.req("DS-03", "DS-05")
def test_a_deactivated_account_is_not_used_and_is_erased_after_the_period() -> None:
    s = Setup(leaver_days=14)
    s.say("Zeig mir die Post")
    s.remember("Vera, merk dir: MARKE-G Kaffee schwarz.")
    asyncio.run(s.shared.save_settings("anna", {"learning_mode": "ask"}))
    # The operator names the channel principal and the assistant of the person.
    asyncio.run(s.shared.deactivate("anna", AT, channel="anna", assistant="vera-anna"))
    asked = len(s.planner.requests)
    assert s.say("Was gibt es Neues?") == []
    assert len(s.planner.requests) == asked
    s.clock.now = AT + 14 * DAY - 1
    asyncio.run(s.rt.retention())
    assert len(s.memory()) == 1
    s.clock.now = AT + 14 * DAY
    asyncio.run(s.rt.retention())
    assert s.memory() == []
    assert asyncio.run(s.shared.settings("anna")) is None
    [proof] = s.shared.proofs
    assert proof["reason"] == "leaver" and proof["at"] == AT + 14 * DAY
    # One count per category, zeros included (ASS-11-A3).
    assert proof["counts"] == {
        **dict.fromkeys(ERASED_TABLES, 0),
        # The log line of the stored entry and its owner index (ADR 0051).
        "memory_log": 1,
        "memory_entry_owners": 1,
        "memory_entries": 1,
        # One mark per turn: the post, the phrase and the answer to its card.
        "memory_source_marks": 3,
        "person_settings": 1,
    }
    assert "MARKE" not in json.dumps(proof) and "anna" not in json.dumps(proof)
    # The erasure keys cases, drafts and mutes by what the operator recorded,
    # never by what the core passes (ADR 0042).
    assert s.shared.erased_for == [("anna", "anna", "vera-anna", 14)]
    [row] = [r for r in s.audit if r["operation"] == "person_erase"]
    assert row["effect"] == "delete" and row["detail"] == {
        "objects": [
            "memory_entries",
            "memory_entry_owners",
            "memory_log",
            "memory_source_marks",
            "person_settings",
        ],
        "count": 7,
    }
    # Erased once: later runs write no second proof, no audit row, no journal line.
    erased = [k for k, _ in s.log if k == "retention.erased"]
    s.clock.now = AT + 20 * DAY
    assert asyncio.run(s.rt.retention()) == {}
    assert asyncio.run(s.rt.retention()) == {}
    assert len(s.shared.proofs) == 1
    assert len([r for r in s.audit if r["operation"] == "person_erase"]) == 1
    assert [k for k, _ in s.log if k == "retention.erased"] == erased


class _Inbox:
    def __init__(self, *events: dict[str, Any]) -> None:
        self.rows = {(e["source"], e["id"]): e for e in events}

    async def pending(self) -> list[dict[str, Any]]:
        return list(self.rows.values())

    async def done(self, source: str, event_id: str) -> None:
        self.rows.pop((source, event_id), None)


class _Silent:
    async def send(  # noqa: PLR0913 - the sender's parts
        self,
        room: str,
        text: str,
        key: str,
        *,
        code: str = "",
        card: str = "",
        label: str = "",
        action: Any = None,
        params: Any = None,
    ) -> Any:
        raise AssertionError("a retention event sends nothing")

    async def stop_typing(self, room: str, key: str) -> None: ...


@pytest.mark.req("DS-05", "FA-61")
def test_the_run_is_started_by_the_signed_retention_event_not_by_a_timer() -> None:
    from app.services.core_worker import RETENTION_TYPE, Worker  # noqa: PLC0415

    runs: list[int] = []

    async def run() -> object:
        runs.append(1)
        raise RuntimeError("database away")

    tick = {"specversion": "1.0", "id": "t1", "source": "flow", "type": RETENTION_TYPE, "data": {}}
    inbox, log = _Inbox(tick), []
    w = Worker(inbox, Setup().rt.turn, _Silent(), lambda k, f: log.append((k, f)), housekeeping=run)
    asyncio.run(w.drain())
    # A failing run is logged without content and does not stop the worker.
    assert runs == [1] and inbox.rows == {}
    assert log == [("retention.failed", {"error": "RuntimeError"})]


def _system(s: Setup) -> str:
    return str(s.planner.requests[-1][0]["content"])


def _remember_d_a(s: Setup) -> None:
    s.say("Zeig mir D-a")
    s.remember("Vera, merk dir: MARKE-G-DA Frist ist der 3.12.")
    [e] = s.memory()
    assert e.label == SOURCE


@pytest.mark.req("FA-54")
def test_a_source_entry_is_used_while_check_access_finds_the_source_visible() -> None:
    check = SourceCheck(D_A)
    s = Setup(_show_d_a(), source_check=check)
    _remember_d_a(s)
    s.say("Was steht an?")
    assert "MARKE-G-DA" in _system(s)
    # Only ids go to the check, never content or a title.
    assert check.calls == [("mail", [("message", "d-a")])]
    # Within 60 s the answer is used again without a new call (KE-12).
    s.clock.now += 30
    s.say("Und sonst?")
    assert "MARKE-G-DA" in _system(s)
    assert len(check.calls) == 1


@pytest.mark.req("FA-54", "DS-05")
def test_source_access_revoked_the_entry_is_not_used_and_is_shown_as_blocked() -> None:
    # ASS-07-A1 as changed by Ä-18: 60 s after the revocation anna writes in
    # her direct conversation; the marker is missing from the model request.
    # Without earlier lines: the marker could reach the model only as memory.
    check = SourceCheck(D_A)
    s = Setup(_show_d_a(), source_check=check, history=False)
    _remember_d_a(s)
    s.say("Was steht an?")
    assert "MARKE-G-DA" in _system(s)
    s.clock.now += 1
    check.visible.clear()  # the read right on D-a is withdrawn
    s.clock.now += 60
    s.say("Was steht an?")
    assert "MARKE-G-DA" not in _system(s)
    assert "MARKE-G-DA" not in json.dumps(s.planner.requests[-1])
    [e] = s.memory()
    assert e.state == BLOCKED
    # Blocked for good: no further check, never used again.
    calls = len(check.calls)
    check.visible.add(D_A)
    s.clock.now += 120
    s.say("Was steht an?")
    assert "MARKE-G-DA" not in _system(s)
    assert len(check.calls) == calls
    # One audit row for the write, with a correlation id and without content.
    [row] = [r for r in s.audit if r["operation"] == "memory_block"]
    assert row["effect"] == "write" and row["correlation_id"]
    assert row["detail"] == {"objects": ["memory_entries"], "count": 1}
    assert "MARKE" not in json.dumps(s.audit)
    assert ("memory.blocked", {"count": 1}) in s.log


@pytest.mark.req("FA-54")
def test_a_check_that_fails_keeps_the_entry_out_without_blocking_it() -> None:
    check = SourceCheck(D_A)
    check.down = True
    s = Setup(_show_d_a(), source_check=check)
    _remember_d_a(s)
    s.say("Was steht an?")
    assert "MARKE-G-DA" not in _system(s)
    [e] = s.memory()
    assert e.state == ACTIVE
    assert ("memory.check_failed", {"server": "mail", "code": "ASSIST-TOOLS-UNREACHABLE"}) in s.log
    # The server answers again: the entry is used.
    check.down = False
    s.say("Was steht an?")
    assert "MARKE-G-DA" in _system(s)


@pytest.mark.req("FA-54")
def test_a_personal_entry_is_never_checked() -> None:
    check = SourceCheck()
    s = Setup(source_check=check)
    s.remember("Vera, merk dir: MARKE-G-P Kaffee schwarz.")
    s.say("Was trinke ich gern?")
    assert "MARKE-G-P" in _system(s)
    assert check.calls == []


@pytest.mark.req("FA-54", "DS-05")
def test_a_step_carries_at_most_the_set_number_of_entries_and_no_deleted_or_expired_one() -> None:
    # ASS-07-A5: more entries than the setting; deleted and expired never count.
    s = Setup(memory_per_step=3)
    for i in range(1, 6):
        s.clock.now = AT + i
        s.remember(f"Vera, merk dir: MARKE-{i} Notiz.")
    pairs = asyncio.run(s.shared.memory("anna"))
    newest = max(i for i, _ in pairs)
    asyncio.run(s.shared.forget("anna", newest))
    from dataclasses import replace  # noqa: PLC0415

    asyncio.run(s.shared.remember(replace(pairs[0][1], content="MARKE-ALT", expires_at=AT - 1)))
    s.say("Was weißt du?")
    used = [line for line in _system(s).splitlines() if line.startswith("- MARKE-")]
    assert used == ["- MARKE-4 Notiz.", "- MARKE-3 Notiz.", "- MARKE-2 Notiz."]
