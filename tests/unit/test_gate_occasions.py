"""assist-gate towards the archive for rules on an occasion (F-ASS-13; ASS-15-A2, A5, A6).

The tool server is a stand-in that answers each token with what its person may
read. The exchange records what the gate asked for: the person, the one
audience and the delegation the token came from.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.responses import JSONResponse, Response

from app.auth.registry_grant import GrantMissingError
from app.auth.step_token import StepTokenError
from app.connectors.mcp_client import ToolServerError
from app.core.content import DataClass
from app.core.occasions import Condition, Occasion, OccasionGoneError, OccasionHeldError
from app.core.platform_tools import Operation, Server, ToolError
from app.services.gate_occasions import OccasionLink, occasion_routes

START = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
ARCHIVE = "mcp-paperless"
OBJ = {"type": "object", "properties": {}}
SEARCH_IN = {
    "type": "object",
    "properties": {"ordering": {"type": "string"}, "page_size": {"type": "integer"}},
}
ID_IN = {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def _op(name: str, schema: dict[str, Any], effect: str = "read") -> Operation:
    return Operation(name, {"de": name, "en": name}, effect, DataClass.INTERNAL, schema, "p", True)


SERVER = Server(
    "archive",
    "Archiv",
    "https://archive.internal/mcp",
    "mcp-paperless",
    "aud-mcp-paperless",
    DataClass.CONFIDENTIAL,
    entry_id=ARCHIVE,
    operations=(
        _op("search_documents", SEARCH_IN),
        _op("get_document_metadata", ID_IN),
        _op("list_correspondents", OBJ),
        _op("list_document_types", OBJ),
        _op("list_tags", OBJ),
        _op("delete_document", ID_IN, effect="delete"),
    ),
)


def _doc(rid: int, readers: set[str], minutes: int, **kw: Any) -> dict[str, Any]:
    added = (START + timedelta(minutes=minutes)).isoformat()
    return {"id": rid, "readers": readers, "added": added, "correspondent": 17, **kw}


@dataclass
class Archive:
    """The tool server: each token sees what its person may read."""

    docs: list[dict[str, Any]] = field(default_factory=list)
    calls: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    # What the catalog says of an entry it does not map: None without a valid catalog.
    unmapped: bool | None = False

    @property
    def servers(self) -> dict[str, Server]:
        return {SERVER.name: SERVER}

    def names_entry(self, catalog_id: str) -> bool | None:
        return True if catalog_id == SERVER.entry_id else self.unmapped

    async def delegated(
        self, spec: Server, token: str, tool: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        person = token.removeprefix("token-of-")
        self.calls.append((person, tool, args))
        mine = [
            {k: v for k, v in d.items() if k != "readers"}
            for d in self.docs
            if person in d["readers"]
        ]
        if tool == "get_document_metadata":
            if not any(d["id"] == args["id"] for d in mine):
                raise ToolServerError("ASSIST-TOOLS-FAILED")
            return {"structuredContent": {"id": args["id"]}}
        if tool == "list_correspondents":
            return {"structuredContent": {"results": [{"id": 17, "name": "Lieferant Y"}]}}
        if tool in ("list_document_types", "list_tags"):
            return {"structuredContent": {"results": [{"id": 4, "name": "Rechnung"}, {"id": "x"}]}}
        return {"structuredContent": {"results": mine}}


@dataclass
class Delegations:
    held: dict[str, str] = field(default_factory=lambda: {"anna": "offline-anna"})
    asked: list[tuple[str, str]] = field(default_factory=list)
    silent: bool = False  # the identity provider does not answer

    async def subject(self, person: str, purpose: str) -> str | None:
        self.asked.append((person, purpose))
        if self.silent:
            raise GrantMissingError("identity provider unreachable", "ASSIST-GRANT-IDP")
        return self.held.get(person)


@dataclass
class Exchange:
    steps: list[tuple[str, str, str, str]] = field(default_factory=list)
    ended: bool = False
    broken: bool = False  # the token breaks the rules

    async def step(
        self, subject: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, float]:
        if self.ended:
            raise GrantMissingError("ended")
        if self.broken:
            raise StepTokenError("two audiences", "ASSIST-TOKEN-AUDIENCE")
        self.steps.append((subject, person, target, scope))
        return f"token-of-{person}", 0.0


def _link() -> tuple[OccasionLink, Archive, Delegations, Exchange]:
    archive, delegations, exchange = Archive(), Delegations(), Exchange()
    return OccasionLink(archive, delegations, exchange), archive, delegations, exchange


OCC = Occasion(ARCHIVE, Condition(17, tag_id=9), "einmalig", START)


@pytest.mark.req("FA-61", "SE-03")
def test_a_silent_identity_provider_keeps_the_rule_and_asks_the_archive_nothing() -> None:
    link, archive, delegations, _ = _link()
    delegations.silent = True
    with pytest.raises(ToolError) as exc:  # not OccasionHeldError: the job stays
        _run(link.search("anna", OCC))
    assert exc.value.code == "ASSIST-TOOLS-UNREACHABLE" and archive.calls == []


@pytest.mark.req("FA-61", "SE-02")
def test_a_token_that_breaks_the_rules_holds_the_rule_and_is_never_sent() -> None:
    link, archive, _, exchange = _link()
    exchange.broken = True
    with pytest.raises(OccasionHeldError):
        _run(link.search("anna", OCC))
    assert archive.calls == []


@pytest.mark.req("FA-61")
def test_the_token_of_a_check_is_the_persons_own_for_exactly_the_archive() -> None:
    link, archive, delegations, exchange = _link()
    archive.docs.append(_doc(42, {"anna"}, 2, tags=[9]))
    events = _run(link.search("anna", OCC))
    assert [e.resource_id for e in events] == ["42"]
    # From anna's delegation assist.event, for anna, for the one audience.
    assert delegations.asked == [("anna", "assist.event")]
    assert exchange.steps == [("offline-anna", "anna", "mcp-paperless", "aud-mcp-paperless")]
    assert archive.calls == [("anna", "search_documents", {"ordering": "-added", "page_size": 100})]


@pytest.mark.req("FA-61")
def test_only_documents_of_the_condition_after_the_watermark_that_she_reads_come_back() -> None:
    link, archive, _, _ = _link()
    archive.docs += [
        _doc(1, {"anna"}, 2, tags=[9]),
        _doc(2, {"ben"}, 2, tags=[9]),  # only ben reads it
        _doc(3, {"anna"}, 2, tags=[8]),  # other tag
        _doc(4, {"anna"}, -5, tags=[9]),  # before the watermark
        _doc(5, {"anna"}, 2, tags=[9], correspondent=18),
        {"id": "6", "readers": {"anna"}, "added": START.isoformat(), "correspondent": 17},
    ]
    assert [e.resource_id for e in _run(link.search("anna", OCC))] == ["1"]


@pytest.mark.req("FA-61")
def test_without_the_delegation_nothing_is_asked_and_the_rule_is_held() -> None:
    link, archive, _, exchange = _link()
    with pytest.raises(OccasionHeldError):
        _run(link.search("ben", OCC))
    exchange.ended = True
    with pytest.raises(OccasionHeldError):
        _run(link.search("anna", OCC))
    assert archive.calls == []


@pytest.mark.req("FA-61")
def test_visibility_at_delivery_is_checked_with_her_token() -> None:
    link, archive, _, _ = _link()
    archive.docs.append(_doc(42, {"anna"}, 2))
    archive.docs.append(_doc(43, {"ben"}, 2))
    assert _run(link.visible("anna", ARCHIVE, "42")) is True
    assert _run(link.visible("anna", ARCHIVE, "43")) is False
    assert _run(link.visible("anna", ARCHIVE, "x1")) is False
    assert {p for p, _, _ in archive.calls} == {"anna"}


@pytest.mark.req("FA-61")
def test_names_are_the_ones_she_sees_and_malformed_rows_are_dropped() -> None:
    link, _, _, _ = _link()
    names = _run(link.names("anna", ARCHIVE))
    assert names == {
        "correspondent": {17: "Lieferant Y"},
        "document_type": {4: "Rechnung"},
        "tag": {4: "Rechnung"},
    }


@pytest.mark.req("FA-61")
def test_an_unknown_catalog_entry_or_a_writing_operation_is_never_called() -> None:
    link, archive, _, _ = _link()
    # An entry the catalog does not name is gone: the rule is held (ASS-28-A6).
    with pytest.raises(OccasionGoneError):
        _run(link.search("anna", Occasion("other", Condition(17), "einmalig", START)))
    with pytest.raises(ToolError):
        _run(link._call("anna", ARCHIVE, "delete_document", {"id": 1}))
    with pytest.raises(ToolError):
        _run(link._call("anna", ARCHIVE, "get_document_metadata", {"id": 1, "x": 2}))
    assert archive.calls == []


def _refused(code: str, status: int) -> Response:
    return JSONResponse({"code": code}, status)


async def _ask(handle: Any, body: dict[str, Any]) -> Response:
    answer: Response = await handle(body)
    return answer


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/internal/occasion/search", {"person": "anna"}),
        ("/internal/occasion/search", {"person": "anna", "occasion": {"x": 1}}),
        ("/internal/occasion/search", {"person": "anna", "occasion": OCC.as_dict(), "x": 1}),
        ("/internal/occasion/visible", {"person": "anna", "catalog_id": ARCHIVE}),
        (
            "/internal/occasion/visible",
            {"person": "anna", "catalog_id": ARCHIVE, "resource_id": "1; drop"},
        ),
        ("/internal/occasion/names", {"person": "anna", "catalog_id": "Bad Id"}),
    ],
)
def test_a_call_with_wrong_or_unknown_fields_is_refused(path: str, body: dict[str, Any]) -> None:
    link, archive, _, _ = _link()
    routes = occasion_routes(link, _refused)
    r = _run(_ask(routes[path], body))
    assert r.status_code == 400
    assert archive.calls == []


@pytest.mark.req("FA-61")
def test_the_routes_answer_held_and_events_without_content() -> None:
    link, archive, _, _ = _link()
    archive.docs.append(_doc(42, {"anna"}, 2, tags=[9], title="Vertraulich"))
    routes = occasion_routes(link, _refused)
    r = _run(
        _ask(routes["/internal/occasion/search"], {"person": "anna", "occasion": OCC.as_dict()})
    )
    assert r.status_code == 200
    assert b"Vertraulich" not in r.body
    assert b'"resource_id":"42"' in r.body
    held = _run(
        _ask(routes["/internal/occasion/search"], {"person": "ben", "occasion": OCC.as_dict()})
    )
    assert held.status_code == 409
    assert b"ASSIST-OCCASION-HELD" in held.body


@pytest.mark.req("FA-61")
def test_without_a_valid_catalog_an_unmapped_entry_is_unreachable_not_gone() -> None:
    """ASS-28-A6: only a valid catalog that no longer names the entry makes it gone."""
    link, archive, _, _ = _link()
    occasion = Occasion("other", Condition(17), "einmalig", START)
    for named in (None, True):
        archive.unmapped = named
        with pytest.raises(ToolError) as no:
            _run(link.search("anna", occasion))
        assert no.value.code == "ASSIST-TOOLS-UNREACHABLE"
    assert archive.calls == []
