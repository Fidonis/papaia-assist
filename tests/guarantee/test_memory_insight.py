"""Insight, change, deletion and export of memory (FA-52)."""

from __future__ import annotations

import json

import pytest

from app.core.memory import LearningMode, Statement, learn
from app.core.memory_store import MemoryStore


def entry(text: str, owner: str = "anna") -> object:
    out = learn(
        Statement(text, "principal", f"dm:{owner}", "m1", 0), owner=owner, mode=LearningMode.ASK
    )
    assert out.entry is not None
    return out.entry


def store() -> MemoryStore:
    s = MemoryStore()
    s.add(entry("Ich mag Termine lieber vormittags."))  # type: ignore[arg-type]
    s.add(entry("Bitte keine Emojis."))  # type: ignore[arg-type]
    s.add(entry("Ich lese Mails zweimal am Tag.", owner="ben"))  # type: ignore[arg-type]
    return s


@pytest.mark.req("FA-52")
def test_person_sees_only_own_entries() -> None:
    s = store()
    assert [e.content for _, e in s.view("anna")] == [
        "Ich mag Termine lieber vormittags.",
        "Bitte keine Emojis.",
    ]
    assert len(s.view("ben")) == 1


@pytest.mark.req("FA-52")
def test_change_is_confirmed_by_the_person() -> None:
    s = store()
    eid = s.view("anna")[0][0]
    s.change("anna", eid, "Termine lieber nachmittags.")
    e = dict(s.view("anna"))[eid]
    assert e.content == "Termine lieber nachmittags."
    assert e.confirmed is True
    with pytest.raises(KeyError):
        s.change("ben", eid, "x")


@pytest.mark.req("FA-52")
@pytest.mark.sector("G-17")
def test_deletion_acts_at_once_on_retrieval() -> None:
    s = store()
    eid = s.view("anna")[0][0]
    s.delete("anna", eid)
    assert eid not in dict(s.view("anna"))
    assert all("vormittags" not in e.content for e in s.retrieve("anna"))


@pytest.mark.req("FA-52")
@pytest.mark.sector("E-23", "G-17", "N-19")
def test_deletion_log_is_reapplied_after_restore() -> None:
    s = store()
    backup = s.snapshot()
    eid = s.view("anna")[0][0]
    s.delete("anna", eid)
    restored = MemoryStore.restore(backup, deletion_log=s.deletion_log)
    assert eid not in dict(restored.view("anna"))
    assert len(restored.view("anna")) == 1


@pytest.mark.req("FA-52")
@pytest.mark.sector("H-09")
def test_export_is_machine_readable_and_complete() -> None:
    s = store()
    data = json.loads(s.export("anna"))
    assert {d["content"] for d in data["entries"]} == {
        "Ich mag Termine lieber vormittags.",
        "Bitte keine Emojis.",
    }
    assert {"origin_room", "origin_message", "kind", "derived", "expires_at"} <= set(
        data["entries"][0]
    )
