"""The memory entry with rights label, purpose and expiry (ASS-06, ASS-11; FA-50, DS-05).

The label comes from the context of the step, set by the code, never from
the model: a non-public tool result in the step or in the earlier lines sent
along makes it `quelle`, a group room `raum`, otherwise `persoenlich`. Every
entry carries a purpose from a fixed list, its creation time and an expiry
within the organisation's ceiling.
"""

from __future__ import annotations

import dataclasses

import pytest

from app.core.content import DataClass
from app.core.memory import (
    LABELS,
    PERSONAL,
    PUBLIC,
    PURPOSES,
    ROOM,
    SOURCE,
    LearningMode,
    MemoryEntry,
    SourceRef,
    Statement,
    label_for,
    learn,
    visible_entries,
)
from app.core.retention import LeaverPolicy, MemoryPolicy, RetentionError

AT = 1_800_000_000
DAY = 86_400
D_A = SourceRef("mail", "message", "d-a", DataClass.CONFIDENTIAL)


def stmt(text: str = "Ich mag Termine lieber vormittags.", room: str = "web:anna") -> Statement:
    return Statement(text=text, source="principal", room=room, message_id="k1", at=AT)


def entry(**kw: object) -> MemoryEntry:
    out = learn(stmt(), owner="anna", mode=LearningMode.ASK)
    assert out.entry is not None
    return dataclasses.replace(out.entry, **kw)  # type: ignore[arg-type]


@pytest.mark.req("FA-50")
def test_an_entry_from_the_direct_conversation_has_every_field_filled() -> None:
    # ASS-06-A1: content, kind, origin, label `persoenlich`, purpose, creation and
    # the expiry the organisation set are all filled.
    policy = MemoryPolicy(max_days=180)
    e = learn(stmt(), owner="anna", mode=LearningMode.ASK, policy=policy).entry
    assert e is not None
    assert (e.content, e.kind) == ("Ich mag Termine lieber vormittags.", "preference")
    assert (e.origin_room, e.origin_message, e.origin_at) == ("web:anna", "k1", AT)
    assert e.label == PERSONAL and e.label_room is None and e.source_refs == ()
    assert e.purpose in PURPOSES
    assert e.created_at == AT
    # Expiry after the organisation's setting.
    assert e.expires_at == AT + 180 * DAY
    assert e.state == "aktiv"


@pytest.mark.req("FA-50")
def test_a_source_in_the_context_makes_the_label_source_with_its_reference() -> None:
    other = SourceRef("wiki", "page", "p-7", DataClass.INTERNAL)
    e = learn(stmt(), owner="anna", mode=LearningMode.ASK, sources=(D_A, other, D_A)).entry
    assert e is not None
    assert e.label == SOURCE
    assert e.source_refs == (D_A, other)
    # The highest class of the sources.
    assert e.data_class is DataClass.CONFIDENTIAL


@pytest.mark.req("FA-50", "FA-54")
def test_the_label_follows_the_context_and_is_never_public() -> None:
    assert label_for((), room="web:anna", room_is_group=False).label == PERSONAL
    room = label_for((), room="!team", room_is_group=True)
    assert (room.label, room.room) == (ROOM, "!team")
    assert label_for((D_A,), room="!team", room_is_group=True).label == SOURCE
    produced = {
        label_for(s, room="r", room_is_group=g).label for s in ((), (D_A,)) for g in (False, True)
    }
    assert PUBLIC in LABELS and PUBLIC not in produced


@pytest.mark.req("FA-50")
def test_learning_takes_no_label_from_outside() -> None:
    # The model or a caller cannot hand in a label: the code alone sets it.
    with pytest.raises(TypeError):
        learn(stmt(), owner="anna", mode=LearningMode.ASK, label=PERSONAL)  # type: ignore[call-arg]


@pytest.mark.req("FA-50")
@pytest.mark.parametrize(
    "kw",
    [
        {"label": "geheim"},
        {"label": SOURCE},  # a source label needs its reference
        {"label": ROOM},  # a room label needs its room
        {"purpose": "werbung"},
        {"state": "irgendwie"},
        # A source entry has at least the class of its sources.
        {"label": SOURCE, "source_refs": (D_A,), "data_class": DataClass.INTERNAL},
    ],
)
def test_an_entry_outside_the_model_is_refused(kw: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="memory entry"):
        entry(**kw)


@pytest.mark.req("FA-50")
@pytest.mark.parametrize(
    "ref",
    [
        ("", "message", "x"),
        ("mail", "message", "a b"),
        ("mail", "message", "x" * 201),
        ("mail", "mess\nage", "x"),
    ],
)
def test_a_source_reference_holds_only_short_ids(ref: tuple[str, str, str]) -> None:
    with pytest.raises(ValueError, match="source reference"):
        SourceRef(*ref, DataClass.INTERNAL)


@pytest.mark.req("FA-50")
def test_a_source_reference_round_trips_as_json_and_rejects_unknown_fields() -> None:
    assert SourceRef.from_json(D_A.as_json()) == D_A
    with pytest.raises(ValueError, match="source reference"):
        SourceRef.from_json({**D_A.as_json(), "title": "Vertrag"})
    with pytest.raises(ValueError, match="source reference"):
        SourceRef.from_json({**D_A.as_json(), "data_class": 9})


@pytest.mark.req("FA-54")
def test_only_entries_allowed_in_the_room_are_used() -> None:
    mine = entry()
    src = entry(label=SOURCE, source_refs=(D_A,), data_class=D_A.data_class)
    room = entry(label=ROOM, label_room="!team")
    locked = entry(state="gesperrt")
    every = [mine, src, room, locked]
    assert visible_entries(every, room="web:anna", room_is_group=False) == [mine]
    assert visible_entries(every, room="!team", room_is_group=True) == [room]
    assert visible_entries(every, room="!other", room_is_group=True) == []


@pytest.mark.req("DS-05")
def test_an_entry_is_due_at_its_own_expiry_or_at_the_ceiling() -> None:
    policy = MemoryPolicy(max_days=30)
    e = entry(expires_at=AT + 10 * DAY)
    assert not policy.due(e, now=AT + 10 * DAY - 1)
    assert policy.due(e, now=AT + 10 * DAY)
    # An entry that lives longer than a shortened ceiling is due at the ceiling.
    long = entry(expires_at=AT + 300 * DAY)
    assert not policy.due(long, now=AT + 30 * DAY - 1)
    assert policy.due(long, now=AT + 30 * DAY)


@pytest.mark.req("DS-05")
@pytest.mark.parametrize("days", [0, -1, 1096])
def test_the_memory_ceiling_cannot_go_beyond_36_months(days: int) -> None:
    with pytest.raises(RetentionError):
        MemoryPolicy(max_days=days)


@pytest.mark.req("DS-05", "DS-03")
def test_a_leaver_is_erased_only_after_the_set_period() -> None:
    policy = LeaverPolicy(delete_after_days=14)
    assert not policy.erase_due(AT, now=AT + 14 * DAY - 1)
    assert policy.erase_due(AT, now=AT + 14 * DAY)
    assert LeaverPolicy(delete_after_days=0).erase_due(AT, now=AT)
    with pytest.raises(RetentionError):
        LeaverPolicy(delete_after_days=91)


@pytest.mark.req("DS-05", "OP-09")
def test_the_settings_of_retention_are_read_and_checked_at_start() -> None:
    from app.services.main import retention_policies  # noqa: PLC0415

    memory, leaver = retention_policies({})
    assert (memory.max_days, leaver.delete_after_days) == (1095, 30)
    memory, leaver = retention_policies(
        {"ASSIST_MEMORY_MAX_DAYS": " 90 ", "ASSIST_LEAVER_DELETE_DAYS": "0"}
    )
    assert (memory.max_days, leaver.delete_after_days) == (90, 0)
    for bad in ({"ASSIST_MEMORY_MAX_DAYS": "1096"}, {"ASSIST_LEAVER_DELETE_DAYS": "zwei"}):
        with pytest.raises(SystemExit):
            retention_policies(bad)


@pytest.mark.req("DS-05", "FA-52")
def test_a_changed_entry_keeps_the_expiry_of_the_organisation() -> None:
    from app.core.memory_store import MemoryStore  # noqa: PLC0415

    s = MemoryStore(policy=MemoryPolicy(max_days=90))
    eid = s.add(entry(created_at=AT, expires_at=AT + 90 * DAY))
    s.change("anna", eid, "Termine lieber nachmittags.")
    [(_, e)] = s.view("anna")
    assert e.confirmed and e.expires_at == AT + 90 * DAY
    # A restored store keeps the ceiling it was made with.
    back = MemoryStore.restore(s.snapshot(), deletion_log=[], policy=MemoryPolicy(max_days=30))
    back.change("anna", eid, "Termine lieber abends.")
    assert back.view("anna")[0][1].expires_at == AT + 30 * DAY
