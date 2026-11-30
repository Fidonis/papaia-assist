"""The question's correlation id on every room rights check and read (ASS-22-A13, A11).

assist-core makes one correlation id per question and hands it to the gate
with the room. The gate sends it on the asker's own read and on every
member's `check_access`, which also carries `purpose: rights_check`; the tool
server's stand-in records both. assist-core writes one `papaia.audit/1` row
per room question with the same id: room, members checked, calls, whether
the limit applied; counts only, no id of another member. The rig is the gate
between the stand-in identity provider and a stand-in archive.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.audit import validate_event
from papaia_kit.correlation import is_valid_correlation_id
from standins.catalog import entry, operation
from standins.tool_rig import SEARCH_OP, Rig, run

from app.auth.audit import AuditLog
from app.core.platform_tools import ALL, RoomContext, ToolError
from app.core.room_checks import LIMIT_CODE, PURPOSE, Question, RoomChecks
from app.services.main import CORE_WRITER

CID = "0193c1a2-7b3e-7c4d-8e5f-0a1b2c3d4e5f"
ROOM = "web:room:" + "d" * 32
# What each person may read in the archive; anna asks, ben and cem are present.
READS = {"anna": {"d-alle", "d-ab", "d-a"}, "ben": {"d-alle", "d-ab"}, "cem": {"d-alle"}}
GROUP = RoomContext("group", ("ben", "cem"), 3)
ROOM_SEARCH = {**SEARCH_OP, "rights_check": "server_and_check_access"}
ARCHIVE = entry(
    "docs.archive",
    "mcp-docs",
    ROOM_SEARCH,
    operation("check_access", effect="check"),
    title="Archiv",
)


def rig(tmp_path: Path, *, per_minute: int = 240) -> Rig:
    r = Rig(tmp_path, ARCHIVE, per_minute=per_minute)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    for member in ("ben", "cem"):
        r.delegate(member, "assist.room-check")

    def structured(sub: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool == "check_access":
            rows = [{**x, "allowed": x["id"] in READS[sub]} for x in args["resources"]]
            return {"results": rows}
        return {"items": [{"type": "document", "id": d} for d in sorted(READS[sub])]}

    r.docs.structured = structured
    return r


def ask(r: Rig, room: RoomContext | None, question: Question | None) -> dict[str, Any]:
    [o] = run(r.core.tool_offers("anna"))
    return dict(
        run(
            r.core.tool_call(
                "anna",
                o["server"],
                o["tool"],
                o["pin"],
                {"query": "Vertrag"},
                room=room,
                question=question,
            )
        )
    )


def traced(r: Rig) -> list[tuple[str, str, dict[str, Any], str]]:
    """(subject, tool, `_meta`, correlation header) of every call at the archive."""
    return [
        (sub, tool, meta, header)
        for (sub, tool, _), (meta, header, _) in zip(r.docs.calls, r.docs.traces, strict=True)
    ]


@pytest.mark.req("SE-11", "AR-16")
def test_ass_22_a13_every_check_of_a_room_question_carries_its_id_and_purpose(
    tmp_path: Path,
) -> None:
    """ASS-22-A13: ben's and cem's checks carry the question's id and `rights_check`."""
    r = rig(tmp_path)
    out = ask(r, GROUP, Question(CID, ROOM))
    assert [i["id"] for i in json.loads(out["text"])["items"]] == ["d-alle"]
    calls = traced(r)
    checks = [c for c in calls if c[1] == "check_access"]
    assert [c[0] for c in checks] == ["ben", "cem"]
    for _, _, meta, header in checks:
        assert meta == {"correlation_id": CID, "purpose": PURPOSE}
        assert header == CID
    # The asker's own read carries the same id and no purpose of a rights check.
    [read] = [c for c in calls if c[1] == "search_documents"]
    assert read == ("anna", "search_documents", {"correlation_id": CID}, CID)
    assert out["checks"] == {"calls": 2, "limited": False}
    r.only_persons()


@pytest.mark.req("SE-11", "AR-16")
def test_ass_22_a13_the_audit_row_of_the_question_carries_the_same_id(tmp_path: Path) -> None:
    """ASS-22-A13: one row per room question, with the id the tool server recorded."""
    r = rig(tmp_path)
    question = Question(CID, ROOM)
    tally = RoomChecks()
    tally.add(ask(r, GROUP, question))
    tally.add(ask(r, GROUP, question))  # a second read of the same question
    rows: list[dict[str, Any]] = []
    tally.audit(AuditLog(writer=CORE_WRITER, emit=rows.append), sub="anna", question=question)
    [row] = rows
    assert {meta["correlation_id"] for *_, meta, _ in traced(r)} == {row["correlation_id"]}
    assert row["correlation_id"] == CID
    assert (row["operation"], row["effect"], row["result"]) == (
        "room_rights_check",
        "check",
        "allowed",
    )
    assert row["object_ref"] == {"type": "room", "id": ROOM}
    # Members checked and calls of the whole question; who was checked is not in the row.
    assert row["detail"] == {"count": 2, "rows": 4}
    assert row["sub"] == "anna" and "ben" not in json.dumps(row) and "cem" not in json.dumps(row)
    validate_event(row)


@pytest.mark.req("SE-11", "AR-16")
def test_ass_22_a11_the_limit_in_the_gate_reads_nothing_with_a_members_token(
    tmp_path: Path,
) -> None:
    """ASS-22-A11: a limit of one check per minute: no member's token reaches the archive."""
    r = rig(tmp_path, per_minute=1)
    out = ask(r, GROUP, Question(CID, ROOM))
    assert json.loads(out["text"]) == {"items": []}
    assert out["checks"] == {"calls": 0, "limited": True} and out["withheld"] is True
    assert {sub for sub, *_ in traced(r)} == {"anna"}
    assert all(c["sub"] == "anna" for c in r.claims)
    tally = RoomChecks()
    tally.add(out)
    rows: list[dict[str, Any]] = []
    tally.audit(
        AuditLog(writer=CORE_WRITER, emit=rows.append), sub="anna", question=Question(CID, ROOM)
    )
    [row] = rows
    assert (row["result"], row["error_code"], row["detail"]) == (
        "denied",
        LIMIT_CODE,
        {"count": 0, "rows": 0},
    )
    validate_event(row)


@pytest.mark.req("AR-16")
def test_a_read_through_the_gate_carries_the_correlation_id_header(tmp_path: Path) -> None:
    """A direct read carries the question's id; without one the gate makes one per call."""
    r = rig(tmp_path)
    ask(r, None, Question(CID, "web:anna"))
    ask(r, None, None)
    (_, _, meta1, h1), (_, _, meta2, h2) = traced(r)
    assert (meta1, h1) == ({"correlation_id": CID}, CID)
    assert is_valid_correlation_id(h2) and meta2 == {"correlation_id": h2} and h2 != CID


@pytest.mark.req("AR-16", "SE-11")
def test_a_correlation_id_of_the_wrong_form_is_replaced_once_for_the_whole_call(
    tmp_path: Path,
) -> None:
    """ASS-22-A13: a bad id from the caller is replaced; read and checks share the new one."""
    r = rig(tmp_path)
    [o] = run(r.core.tool_offers("anna"))
    bad = "Bearer abc.def.ghi"
    run(
        r.core._tools(  # noqa: SLF001 - the gate's wire form with a value the client never sends
            "call",
            "anna",
            server=o["server"],
            tool=o["tool"],
            pin=o["pin"],
            args={"query": "Vertrag"},
            assistant="pages",
            room=GROUP.to_json(),
            question={"id": bad, "room": ROOM},
        )
    )
    ids = {header for *_, header in traced(r)} | {m["correlation_id"] for *_, m, _ in traced(r)}
    [cid] = ids
    assert is_valid_correlation_id(cid) and cid != bad
    assert len(traced(r)) == 3


@pytest.mark.req("SE-11")
@pytest.mark.parametrize(
    "extra",
    [
        {},  # a group room without its question
        {"question": {"id": CID, "room": ROOM, "members": ["ben"]}},
        {"question": {"id": CID, "room": "web:raum mit leerzeichen"}},
        {"question": {"id": CID, "room": ROOM}, "purpose": "rights_check"},
    ],
)
def test_a_room_call_without_a_well_formed_question_is_refused_before_any_call(
    tmp_path: Path, extra: dict[str, Any]
) -> None:
    r = rig(tmp_path)
    [o] = run(r.core.tool_offers("anna"))
    with pytest.raises(ToolError) as no:
        run(
            r.core._tools(  # noqa: SLF001 - the gate's wire form
                "call",
                "anna",
                server=o["server"],
                tool=o["tool"],
                pin=o["pin"],
                args={"query": "Vertrag"},
                room=GROUP.to_json(),
                **extra,
            )
        )
    assert no.value.code == "ASSIST-GATE-REQUEST"
    assert r.docs.calls == [] and r.tallies.rows == []
