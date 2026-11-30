"""Tool servers as the platform catalog describes them (ASS-28, ADR 0032).

Pure rules: which entries of `platform/services.json` become tool servers of
the assistant, under which name, and what the pin of a released tool covers.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from papaia_kit.catalog import Catalog, ServicesReader, parse_services
from standins.catalog import document, entry, operation, write

from app.core.catalog_tools import CatalogDirectory, servers_of
from app.core.content import DataClass

ROOT = Path(__file__).resolve().parents[2]
SEARCH = operation("search_documents", title="Dokumente suchen", data_class="employee")
NOTE = operation("add_note", effect="write")


def catalog(*entries: dict[str, object]) -> Catalog:
    return parse_services(json.dumps(document(*entries)).encode())


@pytest.mark.req("AR-05", "AR-13")
def test_each_mcp_entry_for_persons_becomes_one_server_with_its_operations() -> None:
    docs = entry("docs.archive", "mcp-docs", SEARCH, NOTE, title="Archiv")
    ui = {**entry("studio", "mcp-studio"), "kind": "ui"}
    ui.pop("operations")
    (server,) = servers_of(catalog(docs))
    assert (server.name, server.entry_id, server.url, server.audience, server.scope) == (
        "docs-archive",
        "docs.archive",
        "http://docs-mcp:8000/mcp",
        "mcp-docs",
        "aud-mcp-docs",
    )
    assert server.titles == {"de": "Archiv", "en": "Archiv"} and server.running
    ops = {o.name: o for o in server.operations}
    assert ops["search_documents"].effect == "read"
    assert ops["search_documents"].data_class is DataClass.CONFIDENTIAL
    assert ops["add_note"].effect == "write"
    # The server's ceiling is the highest class of its operations.
    assert server.data_class is DataClass.CONFIDENTIAL


@pytest.mark.req("AR-05", "SE-02")
@pytest.mark.parametrize(
    "unfit",
    [
        entry("mail.box", "mcp-mailbox", SEARCH),  # looks like the assistant's own tools
        entry("svc.only", "mcp-svc", SEARCH, identity=("service",)),  # no token of a person
        entry("other.gate", "mcp-other", SEARCH, azp=("flow-engine",)),  # not for the gate
    ],
)
def test_entries_the_assistant_cannot_use_are_left_out(unfit: dict[str, object]) -> None:
    assert servers_of(catalog(unfit)) == ()


@pytest.mark.req("AR-13", "AR-05")
def test_a_module_reached_over_rest_is_no_tool_server_and_has_no_code_here() -> None:
    """ASS-33: a module is asked only on the way of the catalog, never by code of its own.

    Its entries of kind `rest` are not called by the assistant in the first
    delivery; the assistant holds no name, address or operation of the module.
    """
    metrics = entry(
        "data.metrics", "papaia-data", operation("find_dataset", via="rest"), kind="rest"
    )
    assert servers_of(catalog(metrics)) == ()
    own = re.compile(
        r"papaia[-_]data(?![-_]class)|data\.(metrics|find_dataset|list_metrics|query_metric|get_evidence)"
    )
    found = [
        f"{path.relative_to(ROOT)}:{n}"
        for path in sorted((ROOT / "src" / "app").rglob("*.py"))
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if own.search(line)
    ]
    assert found == []


@pytest.mark.req("AR-05")
def test_two_entries_with_one_name_are_both_left_out() -> None:
    a, b = entry("docs.archive", "mcp-a", SEARCH), entry("docs-archive", "mcp-b", SEARCH)
    keep = entry("wiki.pages", "mcp-wiki", SEARCH)
    assert [s.name for s in servers_of(catalog(a, b, keep))] == ["wiki-pages"]
    # An entry that names the gate among its parties is taken.
    assert servers_of(catalog(entry("x.y", "mcp-x", SEARCH, azp=("assist-gate",))))


@pytest.mark.req("AR-05")
@pytest.mark.sector("E-02")
def test_the_pin_of_an_operation_follows_only_that_operation() -> None:
    before = {
        o.name: o.pin
        for o in servers_of(catalog(entry("d.a", "mcp-d", SEARCH, NOTE)))[0].operations
    }
    other_note = {**NOTE, "title": {"de": "Neu", "en": "New"}}
    after = {
        o.name: o.pin
        for o in servers_of(catalog(entry("d.a", "mcp-d", SEARCH, other_note)))[0].operations
    }
    assert before["search_documents"] == after["search_documents"]
    assert before["add_note"] != after["add_note"]
    moved = servers_of(catalog({**entry("d.a", "mcp-d2", SEARCH, NOTE)}))[0].operations
    assert {o.name: o.pin for o in moved}["search_documents"] != before["search_documents"]


@pytest.mark.req("AR-05")
def test_operations_the_planner_cannot_take_are_not_offerable() -> None:
    dotted = operation("search.docs")
    rest = operation("list_items", via="rest")
    flat = operation("flat", schema={"type": "string"})
    (server,) = servers_of(catalog(entry("d.a", "mcp-d", SEARCH, dotted, rest, flat)))
    offerable = {o.name: o.offerable for o in server.operations}
    assert offerable == {"search_documents": True, "search.docs": False, "flat": False}


@pytest.mark.req("AR-13")
def test_the_directory_follows_the_file_and_keeps_the_last_valid_state(tmp_path: Path) -> None:
    path, now = tmp_path / "services.json", [0.0]
    directory = CatalogDirectory(ServicesReader(path, clock=lambda: now[0]))
    assert directory() == ()
    write(path, entry("d.a", "mcp-d", SEARCH))
    now[0] += 31
    assert [s.name for s in directory()] == ["d-a"]
    path.write_text("{ not json", encoding="utf-8")
    now[0] += 31
    assert [s.name for s in directory()] == ["d-a"]


@pytest.mark.req("AR-13")
def test_no_file_of_tool_servers_is_read_in_the_product() -> None:
    # The catalog is the one source (ASS-28-A8): the old setting is gone.
    found = subprocess.run(
        [
            "git",
            "grep",
            "-n",
            "ASSIST_TOOL_SERVERS_FILE",
            "--",
            "src",
            "deploy",
            "docker",
            ".env.example",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert found.stdout == ""
