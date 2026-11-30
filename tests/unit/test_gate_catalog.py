"""Tool servers from the platform catalog, released per organisation and person (ASS-28, ASS-29).

Checked at module level against the kit's catalog reader on a file, stand-ins
of the identity provider and of a tool server, not on a live system.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import jwt
import pytest
from papaia_kit.audit import validate_event
from standins.catalog import DOCS_SCHEMA, entry, operation
from standins.keycloak import GATE, ISSUER
from standins.tool_rig import (
    DOCS,
    ID_SCHEMA,
    LIVE_SEARCH,
    NOTE_OP,
    SEARCH_OP,
    TAG,
    TAG_SCHEMA,
    WIKI,
    Rig,
    archive,
    offered_tag,
    run,
    subjects,
)

from app.core.platform_tools import ALL, PERSONS, PlatformTool, ToolError, effect_of
from app.errors import CATALOG, message


@pytest.mark.req("AR-05", "AR-13")
def test_a_server_of_the_catalog_appears_without_a_file_of_the_assistant_or_a_restart(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    # Stand-alone (no catalog yet): nothing is listed, nothing fails.
    assert run(r.api.tool_list("ada")) == []
    r.catalog(DOCS)
    [docs] = run(r.api.tool_list("ada"))
    assert (docs["server"], docs["title"], docs["data_class"]) == (
        "docs-archive",
        "Archiv",
        "confidential",
    )
    tools = {t["tool"]: t for t in docs["tools"]}
    # Title, data class and effect of each tool come from the catalog entry.
    assert tools["search_documents"]["title"] == "Dokumente suchen"
    assert tools["search_documents"]["effect"] == "read"
    assert tools["search_documents"]["data_class"] == "confidential"
    assert tools["add_note"]["effect"] == "write"
    # A writing tool can be released, but only as one behind a card (ADR 0055).
    assert tools["add_note"]["offerable"] is True and tools["add_note"]["writes"] is True
    assert tools["search_documents"]["writes"] is False
    # The list of the administration is the catalog's, not a call with the
    # administrator's token: the server was not asked.
    assert r.docs.lists == 0 and r.tokens == []


@pytest.mark.req("SE-21", "AR-05")
def test_before_a_release_no_call_reaches_the_server(tmp_path: Path) -> None:
    r = Rig(tmp_path, DOCS)
    assert r.offers("anna") == []
    with pytest.raises(ToolError) as no:
        run(r.core.tool_call("anna", "docs-archive", "search_documents", "sha256:x", {}))
    assert no.value.code == "ASSIST-TOOLS-NOT-RELEASED"
    assert r.docs.lists == 0 and r.docs.calls == [] and r.tokens == []


@pytest.mark.req("SE-02", "SE-04", "SE-21")
def test_a_release_for_the_organisation_calls_with_the_token_of_the_person(tmp_path: Path) -> None:
    r = Rig(tmp_path, DOCS)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    r.docs.answer = lambda sub, tool, args: f"D-a for {sub}"
    assert r.ask("anna")["text"] == "D-a for anna"
    assert subjects(r.docs) == ["anna"]
    claims = jwt.decode(r.tokens[-1].removeprefix("Bearer "), options={"verify_signature": False})
    # Exactly one audience, the server's; the person who asked; the gate as party.
    assert claims["aud"] == "mcp-docs" and claims["sub"] == "anna"
    assert claims["azp"] == GATE[0] and claims["iss"] == ISSUER


@pytest.mark.req("FA-77")
def test_a_person_who_switched_the_server_off_is_not_called_for(tmp_path: Path) -> None:
    r = Rig(tmp_path, DOCS)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    run(r.api.tool_switch("anna", "docs-archive", on=False))
    assert r.offers("anna") == []
    r.ask("ben")
    assert subjects(r.docs) == ["ben"]


@pytest.mark.req("SE-21", "FA-77")
def test_a_release_for_named_persons_calls_only_for_them(tmp_path: Path) -> None:
    r = Rig(tmp_path, DOCS)
    run(
        r.api.tool_release(
            "ada", "docs-archive", "search_documents", scope=PERSONS, reads_only=True
        )
    )
    # The administration names ben; he did not have to ask first.
    run(r.api.tool_settle("ada", "docs-archive", "search_documents", "ben", grant=True))
    assert r.offers("anna") == []
    r.ask("ben")
    assert subjects(r.docs) == ["ben"]
    [tool] = [t for t in run(r.api.tool_list("ada"))[0]["tools"] if t["tool"] == "search_documents"]
    assert tool["granted"] == [{"person": "ben", "name": "ben"}]
    with pytest.raises(ToolError):
        run(r.api.tool_settle("ada", "docs-archive", "search_documents", "no one", grant=True))


@pytest.mark.req("AR-05", "AR-13")
def test_a_removed_entry_is_no_longer_listed_or_called(tmp_path: Path) -> None:
    r = Rig(tmp_path, DOCS, WIKI)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    [offer] = [t for t in run(r.core.tool_offers("anna")) if t["tool"] == "search_documents"]
    r.catalog(WIKI)
    assert [s["server"] for s in run(r.api.tool_list("ada"))] == ["wiki-pages"]
    assert run(r.api.tool_mine("anna")) == []
    assert r.offers("anna") == []
    with pytest.raises(ToolError) as gone:
        run(
            r.core.tool_call(
                "anna", "docs-archive", "search_documents", offer["pin"], {"query": "x"}
            )
        )
    assert gone.value.code == "ASSIST-TOOLS-NOT-RELEASED"
    assert r.docs.calls == []


@pytest.mark.req("AR-05")
@pytest.mark.sector("E-02")
def test_a_released_tool_whose_description_changed_rests_until_released_again(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, DOCS)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    [offer] = run(r.core.tool_offers("anna"))
    wider = {**DOCS_SCHEMA, "properties": {"query": {"type": "string"}, "all": {"type": "boolean"}}}
    changed = operation(
        "search_documents", title="Dokumente suchen", data_class="confidential", schema=wider
    )
    r.catalog(entry("docs.archive", "mcp-docs", changed, NOTE_OP, title="Archiv"))
    assert r.offers("anna") == []
    with pytest.raises(ToolError) as rests:
        run(
            r.core.tool_call(
                "anna", "docs-archive", "search_documents", offer["pin"], {"query": "x"}
            )
        )
    assert rests.value.code == "ASSIST-TOOLS-CHANGED" and r.docs.calls == []
    [tool] = [t for t in run(r.api.tool_list("ada"))[0]["tools"] if t["tool"] == "search_documents"]
    assert (tool["scope"], tool["changed"]) == ("", True)
    # The other tool of the entry is not touched by it; a new release lifts the rest.
    r.docs.tools[0] = {**LIVE_SEARCH, "inputSchema": wider}
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    assert r.offers("anna") == ["docs-archive__search_documents"]


@pytest.mark.req("AR-05")
def test_a_server_that_offers_another_schema_than_its_catalog_entry_is_not_called(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, DOCS)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    [offer] = run(r.core.tool_offers("anna"))
    r.docs.tools[0] = {**LIVE_SEARCH, "inputSchema": {"type": "object", "properties": {}}}
    with pytest.raises(ToolError) as drift:
        run(
            r.core.tool_call(
                "anna", "docs-archive", "search_documents", offer["pin"], {"query": "x"}
            )
        )
    assert drift.value.code == "ASSIST-TOOLS-CHANGED" and r.docs.calls == []


@pytest.mark.req("AR-09", "SE-21")
def test_a_reading_tool_needs_the_confirmation_that_it_reads_and_check_is_never_released(
    tmp_path: Path,
) -> None:
    check = operation("check_access", effect="check")
    r = Rig(tmp_path, entry("docs.archive", "mcp-docs", SEARCH_OP, check, title="Archiv"))
    with pytest.raises(ToolError) as no:
        run(
            r.api.tool_release(
                "ada", "docs-archive", "search_documents", scope=ALL, reads_only=False
            )
        )
    assert no.value.code == "ASSIST-TOOLS-WRITE" and r.store.rows == {}
    with pytest.raises(ToolError) as never:
        run(r.api.tool_release("ada", "docs-archive", "check_access", scope=ALL, reads_only=True))
    assert never.value.code == "ASSIST-TOOLS-WRITE" and r.store.rows == {}


@pytest.mark.req("SE-02", "SE-04")
@pytest.mark.sector("E-05")
def test_anna_reads_her_document_and_ben_gets_the_refusal_of_the_target_system(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path, DOCS)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    r.docs.answer = lambda sub, tool, args: "D-a: Vertrag Anna [marked]"
    r.docs.refusal = lambda sub, tool, args: None if sub == "anna" else "forbidden_or_not_found"
    assert "[marked]" in r.ask("anna")["text"]
    with pytest.raises(ToolError) as refused:
        r.ask("ben")
    # The refusal comes from the target system, mapped to a message of the catalogue.
    assert refused.value.code == "ASSIST-TOOLS-DENIED" and "ASSIST-TOOLS-DENIED" in CATALOG
    assert message("ASSIST-TOOLS-DENIED", "de") != message("ASSIST-TOOLS-DENIED", "en")
    assert subjects(r.docs) == ["anna", "ben"]
    assert r.store.called[-1]["outcome"] == "ASSIST-TOOLS-DENIED"


@pytest.mark.req("SE-21")
@pytest.mark.parametrize(
    ("error_class", "code"),
    [
        ("invalid_input", "ASSIST-TOOL-ARGUMENTS"),
        ("rate_limited", "ASSIST-TOOLS-BUSY"),
        ("upstream_unavailable", "ASSIST-TOOLS-UNREACHABLE"),
        ("class_exceeded", "ASSIST-TOOLS-CLASS"),
        ("contract_mismatch", "ASSIST-TOOLS-CHANGED"),
        ("internal_error", "ASSIST-TOOLS-FAILED"),
    ],
)
def test_refusals_of_the_target_system_are_mapped_to_messages(
    tmp_path: Path, error_class: str, code: str
) -> None:
    r = Rig(tmp_path, DOCS)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    r.docs.refusal = lambda sub, tool, args: error_class
    with pytest.raises(ToolError) as refused:
        r.ask("anna")
    assert refused.value.code == code


@pytest.mark.req("SE-21")
def test_every_change_of_a_release_writes_one_audit_row_without_a_token(tmp_path: Path) -> None:
    r = Rig(tmp_path, DOCS)
    run(
        r.api.tool_release(
            "ada", "docs-archive", "search_documents", scope=PERSONS, reads_only=True
        )
    )
    run(r.api.tool_settle("ada", "docs-archive", "search_documents", "ben", grant=True))
    run(r.api.tool_settle("ada", "docs-archive", "search_documents", "ben", grant=False))
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope="", reads_only=True))
    assert [(a["operation"], a["effect"]) for a in r.audit] == [
        ("tool_release", "write"),
        ("tool_grant", "write"),
        ("tool_revoke", "delete"),
        ("tool_withdraw", "delete"),
    ]
    ids = {a["correlation_id"] for a in r.audit}
    assert len(ids) == len(r.audit)
    for row in r.audit:
        assert row["sub"] == "ada" and row["catalog_id"] == "docs.archive"
        validate_event(row)
        assert "eyJ" not in json.dumps(row)


@pytest.mark.req("AR-05")
def test_a_stopped_entry_is_listed_but_offers_nothing(tmp_path: Path) -> None:
    r = Rig(tmp_path, DOCS)
    run(r.api.tool_release("ada", "docs-archive", "search_documents", scope=ALL, reads_only=True))
    r.catalog(
        entry("docs.archive", "mcp-docs", SEARCH_OP, NOTE_OP, title="Archiv", state="stopped")
    )
    [docs] = run(r.api.tool_list("ada"))
    assert docs["error"] == "ASSIST-TOOLS-UNREACHABLE"
    assert r.offers("anna") == [] and r.docs.lists == 0


# -- writing tools behind a card (ASS-30, PLT-72; ADR 0055) ----------------------


def folder(base: Path, name: str) -> Path:
    (base / name).mkdir()
    return base / name


def tags(r: Rig) -> list[tuple[str, str, Any]]:
    return [c for c in r.docs.calls if c[1] == "set_tag"]


@pytest.mark.req("SE-22", "AR-05")
def test_no_write_without_confirmation(tmp_path: Path) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    assert offer["effect"] == "write"
    assert offer["titles"] == {
        "tool": {"de": "Schlagwort setzen", "en": "Schlagwort setzen"},
        "server": {"de": "Archiv", "en": "Archiv"},
    }
    # The way of a reading call refuses a writing tool: nothing reaches the archive.
    with pytest.raises(ToolError) as no:
        run(r.core.tool_call("anna", "docs-archive", "set_tag", offer["pin"], TAG))
    assert no.value.code == "ASSIST-TOOLS-CONFIRM" and r.docs.calls == []
    assert "ASSIST-TOOLS-CONFIRM" in CATALOG


@pytest.mark.req("SE-22", "AR-05")
def test_the_card_names_the_targets_current_title_and_writes_nothing(tmp_path: Path) -> None:
    r = archive(tmp_path)
    run(r.api.tool_release("ada", "docs-archive", "get_document", scope=ALL, reads_only=True))
    offer = offered_tag(r, "anna")
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))
    assert card["action"]["de"] == "Schlagwort setzen" and card["server"]["de"] == "Archiv"
    # The title comes from the archive, read with anna's own token (ASS-30-A1).
    assert card["target"] == {"type": "document", "id": "D-a", "title": "Vertrag Anna"}
    assert card["values"] == [{"name": "Neues Schlagwort", "value": "Steuerpruefung-2026"}]
    assert r.docs.calls == [("anna", "get_document", {"document_id": "D-a"})]
    assert tags(r) == [] and r.audit[-1]["operation"] == "tool_release"


@pytest.mark.req("SE-22", "AR-16", "SE-52")
def test_a_confirmed_card_writes_once_as_the_person_with_one_audit_row(tmp_path: Path) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))["card"]

    async def double_click() -> list[dict[str, Any]]:
        return list(
            await asyncio.gather(
                r.core.tool_confirm("anna", card), r.core.tool_confirm("anna", card)
            )
        )

    first, second = run(double_click())
    third = run(r.core.tool_confirm("anna", card))
    # Exactly one call, by anna's own token: the archive names her as the author (A2, A7).
    assert tags(r) == [("anna", "set_tag", TAG)]
    assert {first["outcome"], second["outcome"], third["outcome"]} == {"done"}
    assert len({first["correlation_id"], second["correlation_id"], third["correlation_id"]}) == 1
    assert third["repeated"] is True
    meta, header, key = r.docs.traces[-1]
    assert meta == {"correlation_id": first["correlation_id"]} and header == meta["correlation_id"]
    assert key == card
    [row] = [a for a in r.audit if a["operation"] == "set_tag"]
    validate_event(row)
    assert row["sub"] == "anna" and row["role"] == "caller" and row["effect"] == "write"
    assert row["object_ref"] == {"type": "document", "id": "D-a"} and row["result"] == "allowed"
    assert row["correlation_id"] == first["correlation_id"] and row["catalog_id"] == "docs.archive"
    # Never a value, a title or a token in the row.
    raw = json.dumps(row)
    assert "Steuerpruefung" not in raw and "Vertrag" not in raw and "eyJ" not in raw
    assert r.store.called[-1]["outcome"] == "ok"


@pytest.mark.req("SE-22", "AR-05")
def test_the_title_is_read_only_through_a_released_unchanged_reader(tmp_path: Path) -> None:
    """A reader the organisation did not release for this person is never called (ADR 0032)."""

    def card_of(r: Rig) -> dict[str, Any]:
        offer = offered_tag(r, "anna")
        out = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))
        return dict(out["target"])

    only_id = {"type": "document", "id": "D-a", "title": ""}
    # Not released at all: the card names the target by its id only.
    r = archive(folder(tmp_path, "none"))
    assert card_of(r) == only_id and r.docs.calls == []
    # Released for named persons, but not for anna.
    r = archive(folder(tmp_path, "persons"))
    run(r.api.tool_release("ada", "docs-archive", "get_document", scope=PERSONS, reads_only=True))
    assert card_of(r) == only_id and r.docs.calls == []
    # Released, but the server now offers it with other inputs than the catalog names.
    r = archive(folder(tmp_path, "changed"))
    run(r.api.tool_release("ada", "docs-archive", "get_document", scope=ALL, reads_only=True))
    r.docs.tools[0] = {**r.docs.tools[0], "inputSchema": {**ID_SCHEMA, "required": []}}
    assert card_of(r) == only_id and r.docs.calls == []


@pytest.mark.req("SE-22", "SE-52")
def test_a_grant_withdrawn_before_the_confirmation_ends_the_card_with_one_row(
    tmp_path: Path,
) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))["card"]
    run(r.api.revoke("anna"))
    out = run(r.core.tool_confirm("anna", card))
    assert out["outcome"] == "refused" and out["code"] == "ASSIST-GRANT-MISSING"
    assert tags(r) == []
    [row] = [a for a in r.audit if a["operation"] == "set_tag"]
    validate_event(row)
    assert row["result"] == "denied" and row["error_code"] == "ASSIST-GRANT-MISSING"
    assert row["correlation_id"] == out["correlation_id"]
    # Asked again, the card answers the same and writes no second row.
    again = run(r.core.tool_confirm("anna", card))
    assert again["code"] == "ASSIST-GRANT-MISSING" and again["repeated"] is True
    assert len([a for a in r.audit if a["operation"] == "set_tag"]) == 1


@pytest.mark.req("SE-22", "AR-05")
def test_a_tool_that_changed_while_the_card_waited_is_not_called(tmp_path: Path) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))["card"]
    # The server now offers the tool with other inputs than the catalog names (rug pull).
    r.docs.tools[1] = {**r.docs.tools[1], "inputSchema": {**TAG_SCHEMA, "required": []}}
    out = run(r.core.tool_confirm("anna", card))
    assert out["outcome"] == "refused" and out["code"] == "ASSIST-TOOLS-CHANGED"
    assert tags(r) == []
    [row] = [a for a in r.audit if a["operation"] == "set_tag"]
    assert row["result"] == "denied" and row["error_code"] == "ASSIST-TOOLS-CHANGED"
    assert ("tool.changed", "anna", "docs-archive/set_tag") in r.store.events


@pytest.mark.req("SE-22", "SE-52", "AR-16")
def test_a_failure_before_the_call_ends_the_card_with_one_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever breaks before the call, the card keeps an outcome and its audit row."""
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))["card"]
    r.docs.tools[1] = {**r.docs.tools[1], "inputSchema": {**TAG_SCHEMA, "required": []}}

    async def broken(*_: Any) -> None:
        raise RuntimeError("store down")

    monkeypatch.setattr(r.store, "note", broken)
    out = run(r.core.tool_confirm("anna", card))
    assert out["outcome"] == "refused" and out["code"] == "ASSIST-TOOLS-FAILED"
    assert tags(r) == []
    [row] = [a for a in r.audit if a["operation"] == "set_tag"]
    validate_event(row)
    assert row["result"] == "denied" and row["error_code"] == "ASSIST-TOOLS-FAILED"
    assert row["correlation_id"] == out["correlation_id"]
    again = run(r.core.tool_confirm("anna", card))
    assert again["code"] == "ASSIST-TOOLS-FAILED" and again["repeated"] is True
    assert len([a for a in r.audit if a["operation"] == "set_tag"]) == 1


@pytest.mark.req("SE-22", "SE-02")
def test_the_target_systems_refusal_is_the_outcome_and_the_row_says_denied(
    tmp_path: Path,
) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "ben")
    card = run(r.core.tool_prepare("ben", "docs-archive", "set_tag", offer["pin"], TAG))["card"]
    out = run(r.core.tool_confirm("ben", card))
    assert out["outcome"] == "refused" and out["code"] == "ASSIST-TOOLS-DENIED"
    assert tags(r) == [("ben", "set_tag", TAG)]
    [row] = [a for a in r.audit if a["operation"] == "set_tag"]
    assert row["result"] == "denied" and row["error_code"] == "ASSIST-TOOLS-DENIED"
    assert row["correlation_id"] == out["correlation_id"]
    # Asked again, the card does not call again.
    assert run(r.core.tool_confirm("ben", card))["code"] == "ASSIST-TOOLS-DENIED"
    assert len(tags(r)) == 1


@pytest.mark.req("SE-22", "SE-06")
def test_only_the_person_of_the_card_confirms_it_and_only_in_time(tmp_path: Path) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))["card"]
    with pytest.raises(ToolError) as foreign:
        run(r.core.tool_confirm("ben", card))
    assert foreign.value.code == "ASSIST-TOOLS-CARD"
    with pytest.raises(ToolError) as unknown:
        run(r.core.tool_confirm("anna", "x" * 32))
    assert unknown.value.code == "ASSIST-TOOLS-CARD"
    r.now += 601
    with pytest.raises(ToolError) as late:
        run(r.core.tool_confirm("anna", card))
    assert late.value.code == "ASSIST-TOOLS-CARD" and tags(r) == []


@pytest.mark.req("FA-73", "SE-22")
def test_a_stop_ends_a_waiting_card_without_a_call(tmp_path: Path) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))["card"]

    async def stopped(action: str) -> bool:
        return action == "tool.write"

    r.link.stopped = stopped
    out = run(r.core.tool_confirm("anna", card))
    assert out["outcome"] == "refused" and out["code"] == "ASSIST-GATE-STOPPED"
    assert tags(r) == []
    [row] = [a for a in r.audit if a["operation"] == "set_tag"]
    assert row["result"] == "denied"


@pytest.mark.req("SE-22", "AR-05")
def test_the_card_takes_only_the_released_inputs_and_a_named_target(tmp_path: Path) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    for args, code in [
        ({**TAG, "also": "x"}, "ASSIST-TOOL-ARGUMENTS"),
        ({"tag": "x"}, "ASSIST-TOOL-ARGUMENTS"),
        ({"document_id": "D a", "tag": "x"}, "ASSIST-TOOL-TARGET"),
    ]:
        with pytest.raises(ToolError) as no:
            run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], args))
        assert no.value.code == code
    with pytest.raises(ToolError) as pin:
        run(r.core.tool_prepare("anna", "docs-archive", "set_tag", "sha256:x", TAG))
    assert pin.value.code == "ASSIST-TOOLS-CHANGED" and r.docs.calls == []


@pytest.mark.req("SE-56")
def test_only_the_core_prepares_and_confirms_and_no_other_field_is_taken(tmp_path: Path) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    with pytest.raises(ToolError):
        run(r.api.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))
    card = run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))["card"]
    with pytest.raises(ToolError):
        run(r.api.tool_confirm("anna", card))
    extra = run(r.core._call("/internal/tools/confirm", {"person": "anna", "card": card, "x": 1}))
    assert extra.status_code == 400 and tags(r) == []


@pytest.mark.req("SE-22")
def test_an_operation_without_a_known_effect_counts_as_writing() -> None:
    """ASS-30-A6: what the catalog does not declare is never called as a read."""
    assert effect_of(None) == "write" and effect_of("") == "write" and effect_of("move") == "write"
    assert effect_of("read") == "read" and effect_of("check") == "check"
    tool = PlatformTool.from_json(
        {"server": "a", "tool": "b", "description": "d", "schema": {}, "pin": "p"}
    )
    assert tool.writes and tool.effect == "write"


@pytest.mark.req("SE-22")
def test_a_person_has_at_most_twenty_cards_waiting(tmp_path: Path) -> None:
    r = archive(tmp_path)
    offer = offered_tag(r, "anna")
    for _ in range(20):
        run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))
    with pytest.raises(ToolError) as busy:
        run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))
    assert busy.value.code == "ASSIST-TOOLS-CARDS"
    # Another person is not held up, and expired cards make room again.
    run(r.core.tool_prepare("ben", "docs-archive", "set_tag", offered_tag(r, "ben")["pin"], TAG))
    r.now += 601
    run(r.core.tool_prepare("anna", "docs-archive", "set_tag", offer["pin"], TAG))
    assert tags(r) == []
