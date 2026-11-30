"""Memory criteria of the direct conversation, each with the script model (ASS-04 to ASS-17).

One test per criterion, named in its docstring: the request the script model
records is the evidence. Persons and markers are synthetic; no marker reaches
the audit rows or the journal of the service.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from unit.test_memory_runtime import BOT, D_A, Setup, SourceCheck

from app.channels.codec import DirectRoom, decode_event, encode_event
from app.channels.contract import ChannelEvent
from app.channels.web import room_of
from app.core.delivery import Ref
from app.core.memory import BLOCKED, SOURCE
from app.core.memory_capture import CARD_DELETE, FORGET, LIST, REMEMBER
from app.core.reminder_intents import CREATE_TOOL, parse_action
from app.core.turn import PlannerStep, Proposal
from app.db.export import export_person
from app.errors import message

MINUTE = 60


def _show_d_a() -> PlannerStep:
    return PlannerStep(None, (Proposal("mail_read", {"message_id": "d-a"}),))


def _call(tool: str, args: dict[str, Any]) -> PlannerStep:
    return PlannerStep(None, (Proposal(tool, args),))


def _turn(s: Setup, text: str) -> Any:
    """One message in anna's direct conversation of the window; the whole result."""
    s.n += 1
    mid = f"k{s.n}"
    asyncio.run(s.chat.add("anna", "person", text, mid))
    e = ChannelEvent("web", room_of("anna"), "anna", "anna", "message", mid, text, direct=True)
    dm = DirectRoom(room_of("anna"), ("anna", BOT))
    event = encode_event(e, source="assist-web", members=("anna", BOT), dm=dm)
    out = asyncio.run(s.rt.turn(*decode_event(event)))
    for o in out.outgoing:
        if o.room == room_of("anna") and not o.card:
            asyncio.run(s.chat.add("anna", "assistant", o.text, o.key))
    return out


def _sent(s: Setup) -> str:
    return json.dumps(s.planner.requests[-1], ensure_ascii=False)


def _history(s: Setup) -> list[dict[str, Any]]:
    """The lines between the system text and the current message of the last request."""
    return list(s.planner.requests[-1][1:-1])


def _no_marker_logged(s: Setup) -> None:
    assert "MARKE" not in json.dumps(s.audit, ensure_ascii=False)
    assert "MARKE" not in json.dumps(s.log, ensure_ascii=False)


# -- ASS-04 history at the model ---------------------------------------------------


@pytest.mark.req("AR-10", "FA-54")
def test_ass_04_a2_group_room_lines_and_lines_of_others_miss_the_direct_request() -> None:
    """ASS-04-A2: MARKE-R of a group room and every line of another person stay out."""
    s = Setup()
    for n in (1, 2, 3):
        s.say(f"Notiz MARKE-V{n}")
    s.say("Vera, im Raum: MARKE-R", room="!team")
    asyncio.run(s.chat.add("ben", "person", "Bens Zeile MARKE-B", "kb1"))
    s.say("Was hatte ich notiert?")
    sent = _sent(s)
    assert all(f"MARKE-V{n}" in sent for n in (1, 2, 3))
    assert "MARKE-R" not in sent and "MARKE-B" not in sent
    _no_marker_logged(s)


@pytest.mark.req("AR-10", "AR-04")
def test_ass_04_a3_the_request_holds_at_most_the_set_lines_and_a_tool_result_as_extract() -> None:
    """ASS-04-A3: at most the set number of lines; a tool result only as the checked extract."""
    s = Setup(_show_d_a(), history_max_lines=4)
    s.say("Zeig mir D-a")
    # The step after the read: the reader's extract, never the raw mail.
    after_read = json.dumps(s.planner.requests[1], ensure_ascii=False)
    assert "Ein Vertrag." in after_read and "MARKE-D-A" not in after_read
    for n in range(1, 6):
        s.say(f"Frage {n}")
    lines = _history(s)
    assert len(lines) == 4
    assert all(m["role"] in ("user", "assistant") for m in lines)
    assert "MARKE-D-A" not in _sent(s)


# -- ASS-05 entries outlive a restart ------------------------------------------------


@pytest.mark.req("FA-50", "FA-52")
def test_ass_05_a4_an_entry_is_unchanged_after_a_restart_of_the_services() -> None:
    """ASS-05-A4: a new process of assist-core on the same store finds the entry as stored.

    The store across a restart of assist-db is proven live (`make test-live`).
    """
    first = Setup()
    first.remember("Vera, merk dir: MARKE-N Kaffee schwarz.")
    [(eid, stored)] = asyncio.run(first.shared.memory("anna"))
    restarted = Setup()
    restarted.rt.shared = first.shared  # nothing of the first process is kept but the store
    restarted.say("Was trinke ich gern?")
    assert asyncio.run(first.shared.memory("anna")) == [(eid, stored)]
    assert "MARKE-N Kaffee schwarz." in restarted.planner.requests[-1][0]["content"]


# -- ASS-06 the label after a lost read right ---------------------------------------


class _ExportCon:
    """assist-db's export of the person, as `assist.export_person` returns its rows."""

    def __init__(self, s: Setup) -> None:
        self.s = s

    def transaction(self) -> Any:
        class _Tx:
            async def __aenter__(self) -> None: ...

            async def __aexit__(self, *exc: object) -> None: ...

        return _Tx()

    async def execute(self, *args: object) -> None: ...

    async def fetchval(self, query: str, person: str) -> str:
        rows = [
            {
                "id": eid,
                "owner": e.owner,
                "content": e.content,
                "label": e.label,
                "state": e.state,
                "source_refs": [r.as_json() for r in e.source_refs],
            }
            for eid, e in await self.s.shared.memory(person)
        ]
        return json.dumps({"person": person, "tables": {"memory_entries": rows}})


@pytest.mark.req("FA-54", "DS-08")
def test_ass_06_a5_after_the_lost_right_the_entry_is_blocked_unused_and_exported_empty() -> None:
    """ASS-06-A5: blocked, missing from the model request, in the export without content."""
    check = SourceCheck(D_A)
    s = Setup(_show_d_a(), source_check=check, history=False)
    s.say("Zeig mir D-a")
    s.remember("Vera, merk dir: MARKE-G-DA Frist ist der 3.12.")
    [entry] = s.memory()
    assert entry.label == SOURCE  # the model has no say in it (ASS-06-A4)
    check.visible.clear()
    s.clock.now += 15 * MINUTE
    s.say("Was steht an?")
    assert "MARKE-G-DA" not in _sent(s)
    [blocked] = s.memory()
    assert blocked.state == BLOCKED
    exported = asyncio.run(export_person(_ExportCon(s), caller="anna", person="anna"))
    [row] = exported["tables"]["memory_entries"]
    assert row["state"] == BLOCKED and "content" not in row
    assert "MARKE-G-DA" not in json.dumps(exported)
    _no_marker_logged(s)


# -- ASS-08 looking at and deleting entries from the conversation -------------------


@pytest.mark.req("FA-52", "FA-54")
def test_ass_08_a5_the_tools_list_the_own_entries_and_delete_only_after_the_card() -> None:
    """ASS-08-A5: "Einträge zeigen" lists in the conversation; "Eintrag löschen" waits for yes."""
    s = Setup(
        _call(LIST, {}),
        PlannerStep("Das sind Ihre Einträge.", ()),
        _call(FORGET, {"ziel": "Kaffee"}),
        PlannerStep("Bitte bestätigen Sie.", ()),
    )
    s.remember("Vera, merk dir: MARKE-K Kaffee schwarz.")
    s.clock.now += 1
    s.remember("Vera, merk dir: MARKE-T Termine vormittags.")
    listed = _turn(s, "Was weißt du über mich?")
    [shown] = [o.text for o in listed.outgoing if "MARKE-K" in o.text]
    assert "MARKE-T Termine vormittags." in shown
    # The planner hears the count only, never the entries.
    tool = [m for m in s.planner.requests[1] if m["role"] == "tool"]
    assert json.loads(tool[0]["content"]) == {
        "outcome": "listed",
        "code": "ASSIST-MEMORY-LISTED",
        "count": 2,
    }
    asked = _turn(s, "Lösch den Eintrag zu Kaffee")
    [card] = [o for o in asked.outgoing if o.card]
    assert (card.code, card.card) == (CARD_DELETE, "MARKE-K Kaffee schwarz.")
    assert len(s.memory()) == 2  # nothing deleted before the card's answer
    done = _turn(s, "Löschen")
    assert [e.content for e in s.memory()] == ["MARKE-T Termine vormittags."]
    assert [d.reason for d in s.shared.deletions] == ["person"]
    assert any("Gelöscht" in o.text for o in done.outgoing)
    [row] = [r for r in s.audit if r["operation"] == "memory_delete"]
    assert row["effect"] == "delete" and row["correlation_id"]
    _no_marker_logged(s)


@pytest.mark.req("FA-52")
def test_ass_08_a5_keeping_on_the_card_deletes_nothing() -> None:
    """ASS-08-A5: the deletion needs the confirmation on the card; "Behalten" keeps it."""
    s = Setup(_call(FORGET, {"ziel": "kaffee"}), PlannerStep("Bitte bestätigen.", ()))
    s.remember("Vera, merk dir: MARKE-K Kaffee schwarz.")
    _turn(s, "Vergiss das mit dem Kaffee")
    kept = _turn(s, "Behalten")
    assert [e.content for e in s.memory()] == ["MARKE-K Kaffee schwarz."]
    assert s.shared.deletions == []
    assert any("nichts gelöscht" in o.text for o in kept.outgoing)


@pytest.mark.req("FA-52")
@pytest.mark.parametrize(
    "args", [{}, {"ziel": ""}, {"ziel": "x" * 201}, {"ziel": "Kaffee", "id": 1}, {"ziel": 3}]
)
def test_ass_08_a5_a_deletion_call_outside_its_schema_gives_no_card(args: dict[str, Any]) -> None:
    s = Setup(_call(FORGET, args), PlannerStep("Gern.", ()))
    s.remember("Vera, merk dir: MARKE-K Kaffee schwarz.")
    out = _turn(s, "Lösch das")
    assert not any(o.card for o in out.outgoing)
    assert len(s.memory()) == 1


@pytest.mark.req("FA-54", "FA-52")
def test_ass_08_a5_the_list_shows_no_text_the_step_does_not_use() -> None:
    """ASS-08-A5 with ASS-07-A1: a blocked entry and one with a source are counted, not shown."""
    check = SourceCheck()
    s = Setup(
        _show_d_a(),
        PlannerStep("Das ist D-a.", ()),
        _call(LIST, {}),
        PlannerStep("Bitte.", ()),
        source_check=check,
    )
    s.say("Zeig mir D-a")
    s.remember("Vera, merk dir: MARKE-Q Frist ist der 3.12.")
    out = _turn(s, "Was weißt du über mich?")
    text = "\n".join(o.text for o in out.outgoing)
    assert "MARKE-Q" not in text and "1 weitere Einträge" in text


# -- ASS-11 memory off and group rooms ----------------------------------------------


@pytest.mark.req("FA-51", "FA-52")
def test_ass_11_a2_with_memory_off_the_models_call_stores_nothing_and_entries_stay_unused() -> None:
    """ASS-11-A2: no entry, the fixed notice; old entries not in the request, still visible."""
    s = Setup(_call(REMEMBER, {"text": "MARKE-H Tee mit Milch."}), PlannerStep("Gern.", ()))
    s.remember("Vera, merk dir: MARKE-G Kaffee schwarz.")
    asyncio.run(s.shared.save_settings("anna", {"learning_mode": "off"}))
    said = s.say("Behalt bitte im Kopf, dass ich Tee mit Milch trinke.")
    assert message("ASSIST-MEMORY-OFF", "de") in said
    assert "MARKE-G" not in s.planner.requests[0][0]["content"]
    s.say("Was trinke ich gern?")
    # Memory reaches the model only in the system text; the earlier lines are the history.
    assert "MARKE-G" not in s.planner.requests[-1][0]["content"] and "MARKE-H" not in _sent(s)
    assert [e.content for e in s.memory()] == ["MARKE-G Kaffee schwarz."]
    _no_marker_logged(s)


@pytest.mark.req("FA-54")
def test_ass_11_a4_the_models_call_in_a_group_room_gives_no_personal_entry() -> None:
    """ASS-11-A4: "merken" from the script model in a group room stores nothing personal."""
    s = Setup(_call(REMEMBER, {"text": "MARKE-R Abnahme am Freitag."}), PlannerStep("Gern.", ()))
    s.say("Vera, merk dir das bitte.", room="!team")
    s.say("Speichern", room="!team")
    assert s.memory() == []
    assert asyncio.run(s.shared.memory("anna")) == []


# -- ASS-17 a reminder written after a shown source ----------------------------------


@pytest.mark.req("FA-41", "SE-13")
def test_ass_17_a5_a_reminder_wish_after_a_shown_source_carries_the_source() -> None:
    """ASS-17-A5 (assist-core): the wish names D-a, so its text is labelled `quelle`."""
    s = Setup(
        _show_d_a(),
        _call(CREATE_TOOL, {"text": "MARKE-D-AB Frist prüfen", "zeitausdruck": "morgen um 9"}),
        PlannerStep("Karte folgt.", ()),
    )
    out = _turn(s, "Zeig mir D-a und erinnere mich morgen daran")
    [wish] = [o.action for o in out.outgoing if o.action]
    action = parse_action(wish)
    assert action.refs == (Ref("mail", "message", "d-a"),)
    assert action.text == "MARKE-D-AB Frist prüfen"
    # Without a shown source the wish names none, and the text stays the person's.
    plain = Setup(
        _call(CREATE_TOOL, {"text": "Blumen gießen", "zeitausdruck": "morgen um 9"}),
        PlannerStep("Karte folgt.", ()),
    )
    [wish] = [o.action for o in _turn(plain, "Erinnere mich morgen").outgoing if o.action]
    assert "refs" not in wish and parse_action(wish).refs == ()


@pytest.mark.req("FA-41")
def test_ass_17_a5_a_reminder_wish_names_the_sources_of_the_recent_turns_too() -> None:
    """ASS-17-A5: D-a shown one turn before; the next turn's wish still names it."""
    s = Setup(
        _show_d_a(),
        PlannerStep("Das ist D-a.", ()),
        _call(CREATE_TOOL, {"text": "Frist prüfen", "zeitausdruck": "morgen um 9"}),
        PlannerStep("Karte folgt.", ()),
    )
    _turn(s, "Zeig mir D-a")
    [wish] = [o.action for o in _turn(s, "Erinnere mich daran").outgoing if o.action]
    assert parse_action(wish).refs == (Ref("mail", "message", "d-a"),)
