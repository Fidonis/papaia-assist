"""assist-core logs what it stores and what it sends to the model (ASS-10-A3; ADR 0051).

An entry stored from the conversation (its card answered with "Speichern")
gives one line `created`; every entry
that goes into the system text of a model request gives one line `used`.
Each line has its audit row in the outbox, with the core as the acting
service and the person as `sub`; no row holds the content.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.channels.web import room_of

from .test_memory_runtime import Setup


@pytest.mark.req("SE-41", "SE-52")
def test_storing_and_using_an_entry_are_logged_without_content() -> None:
    s = Setup()
    s.remember("Vera, merk dir: MARKE-L Ich mag kurze Antworten.")
    [(eid, _)] = asyncio.run(s.shared.memory("anna"))
    s.say("Wie soll ich antworten?")
    # The entry went into the system text of the model request.
    assert "MARKE-L" in json.dumps(s.planner.requests[-1])
    lines = list(reversed(asyncio.run(s.shared.memory_log("anna"))))
    assert [(ln.operation, ln.entry) for ln in lines] == [
        ("created", str(eid)),
        ("used", str(eid)),
    ]
    rows = s.shared.outbox
    assert [(r["operation"], r["effect"], r["object_ref"]["id"]) for r in rows] == [
        ("memory_create", "write", str(eid)),
        ("memory_use", "read", str(eid)),
    ]
    assert {(r["sub"], r["service_account"], r["identity_kind"]) for r in rows} == {
        ("anna", "assist-core", "service")
    }
    assert "MARKE-L" not in json.dumps(rows) and "MARKE-L" not in repr(lines)


@pytest.mark.req("SE-41")
def test_a_step_without_a_model_request_uses_no_entry() -> None:
    s = Setup()
    s.remember("Vera, merk dir: Ich mag kurze Antworten.")
    # A group room sends no personal entry to the model, so none is used.
    s.say("Vera, was gibt es Neues?", room="!gruppe")
    s.remember("Vera, merk dir: Ich trinke Tee.")
    used = [ln for ln in asyncio.run(s.shared.memory_log("anna")) if ln.operation == "used"]
    assert used == []
    assert room_of("anna") != "!gruppe"
