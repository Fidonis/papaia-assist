"""The log of memory operations and its audit rows (ASS-10-A3, PLT-19; ADR 0051).

Each operation leaves one line in the person's log and one `papaia.audit/1`
row the kit's outbox writer accepts; neither holds content. The writes are
the contract's "Activity" in the shape of the kit's schema.
"""

from __future__ import annotations

import json
from functools import cache
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from papaia_kit import schemas_dir
from papaia_kit.audit import AuditEventError
from papaia_kit.audit.outbox import prepare_row

from app.core import memory_log as ml

AT = 1_800_000_000.0


@cache
def _activity_schema() -> Draft202012Validator:
    schema = json.loads((schemas_dir() / "me-contract.v2.schema.json").read_text("utf-8"))
    return Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/activity_response"})


def _person(operation: str, **kw: Any) -> ml.Note:
    return ml.by_person(operation, sub="anna", azp="papaia-me", correlation_id="c-1", at=AT, **kw)


def _all_notes() -> list[ml.Note]:
    return [
        ml.by_service(
            ml.CREATED, person="anna", service="assist-core", correlation_id="c-2", at=AT
        ).completed(entry="7"),
        ml.by_service(
            ml.USED, person="anna", service="assist-core", correlation_id="c-3", at=AT, entry="7"
        ),
        _person(ml.CHANGED, entry="7"),
        _person(ml.EXPORTED, count=1),
        _person(ml.DELETED, entry="7"),
        _person(ml.DELETED, name="me_memory_delete_all").completed(count=3),
        ml.refused(
            sub="ada",
            roles=frozenset({"assist-admin"}),
            azp="papaia-me",
            correlation_id="c-4",
            at=AT,
            entry="7",
        ),
    ]


@pytest.mark.req("SE-41", "SE-52")
def test_every_operation_gives_a_row_the_kit_outbox_accepts_without_content() -> None:
    for i, note in enumerate(_all_notes(), start=1):
        created_at, body = prepare_row(note.event, i)
        row = json.loads(body)
        assert row["format"] == "papaia.audit/1"
        assert row["catalog_id"] == "assist.workspace"
        assert created_at.endswith("Z")
        assert "content" not in body and "text" not in body
        if note.entry != ml.ALL:
            assert row["object_ref"] == {"type": "memory_entry", "id": note.entry}
    created, used, changed, exported, deleted, everything, refused = (n.event for n in _all_notes())
    assert (created["operation"], created["effect"], created["identity_kind"]) == (
        "memory_create",
        "write",
        "service",
    )
    assert created["sub"] == "anna" and created["service_account"] == "assist-core"
    assert (used["operation"], used["effect"]) == ("memory_use", "read")
    assert (changed["operation"], changed["effect"]) == ("me_memory_update", "write")
    assert (exported["operation"], exported["effect"]) == ("me_data_export", "read")
    assert (deleted["operation"], deleted["effect"]) == ("me_memory_delete", "delete")
    assert everything["operation"] == "me_memory_delete_all"
    assert everything["detail"] == {"objects": ["memory_entries"], "count": 3}
    assert (refused["result"], refused["sub"], refused["error_code"]) == (
        "denied",
        "ada",
        "ASSIST-API-NOT-FOUND",
    )


@pytest.mark.req("SE-41")
def test_a_refusal_names_the_role_of_the_caller_and_nothing_else_does() -> None:
    notes = _all_notes()
    assert [n.role for n in notes] == ["", "", "", "", "", "", "assist-admin"]
    member = ml.refused(
        sub="ben",
        roles=frozenset({"assist-member"}),
        azp="assist-web",
        correlation_id="c",
        at=AT,
        entry="1",
    )
    assert member.role == "assist-member"
    both = ml.role_of(frozenset({"assist-member", "assist-admin"}))
    assert both == "assist-admin"
    assert ml.role_of(frozenset()) == "none"


@pytest.mark.req("SE-41")
@pytest.mark.parametrize(
    ("operation", "entry", "role"),
    [
        ("read", "1", ""),
        ("created", "1; DROP", ""),
        ("created", "", ""),
        ("refused", "1", ""),
        ("created", "1", "assist-admin"),
        ("refused", "1", "root"),
    ],
)
def test_a_note_has_the_closed_shape(operation: str, entry: str, role: str) -> None:
    with pytest.raises(ml.MemoryLogError):
        ml.Note(operation, entry, 1, AT, "c", "op-0123456789abcdef", {}, role=role)


@pytest.mark.req("SE-52")
def test_a_correlation_id_outside_the_rule_is_replaced_not_cut() -> None:
    long = "x" * 5000 + "\n\x00"
    for raw in (long, "a.b", "Bearer abc", ""):
        note = ml.by_person(
            ml.CHANGED, sub="anna", azp="papaia-me", correlation_id=raw, at=AT, entry="1"
        )
        assert note.correlation_id == note.event["correlation_id"] != raw
        prepare_row(note.event, 1)
    kept = _person(ml.CHANGED, entry="1")
    assert kept.correlation_id == "c-1"


@pytest.mark.req("SE-52")
def test_a_row_with_content_is_refused_by_the_writer_before_it_is_kept() -> None:
    note = _person(ml.CHANGED, entry="1")
    with pytest.raises(AuditEventError):
        prepare_row({**note.event, "text": "Kurze Antworten."}, 1)


@pytest.mark.req("SE-41", "FA-77")
def test_the_writes_are_the_contract_activity_and_use_export_refusal_stay_out() -> None:
    lines = [
        ml.LogLine(AT, n.operation, n.entry, n.count, n.role or None, n.operation_id, "c-1")
        for n in _all_notes()
    ]
    entries = [a for a in (line.activity() for line in lines) if a is not None]
    assert [e["action"] for e in entries] == ["create", "update", "delete", "delete_all"]
    assert all(e["group"] == "memory_entries" for e in entries)
    errors = list(_activity_schema().iter_errors({"entries": entries}))
    assert errors == []
