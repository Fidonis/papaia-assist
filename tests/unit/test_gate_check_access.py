"""assist-gate asks a tool server whether a person may still see a source (ASS-07, ADR 0046).

The core keeps only ids of the sources an entry came from. Before such an
entry is used, the gate calls the standard operation `check_access` of the
source's server with the person's own token: ids in, allowed or not out, no
content and no titles. Checked against stand-ins of the identity provider
and of a tool server, not on a live system.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
from typing import Any

import httpx
import jwt
import pytest
from fastapi import FastAPI
from papaia_kit.catalog import parse_services
from standins.catalog import document, entry, operation
from standins.keycloak import GATE, ISSUER, StandInKeycloak
from standins.mcp import StandInToolServer

from app.auth.registry_grant import GateExchange, MemoryGrantStore, RegistryGrants
from app.auth.sealed import SealedStore
from app.core.catalog_tools import servers_of
from app.core.platform_tools import ALL, ToolError
from app.services.gate_link import GateClient, add_gate_routes
from app.services.gate_tools import MemoryToolStore, ToolLink

DOC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["document_id"],
    "properties": {"document_id": {"type": "string", "maxLength": 64}},
}
CHECK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["resources", "right"],
    "properties": {
        "resources": {"type": "array", "maxItems": 100},
        "right": {"enum": ["read", "write", "delete"]},
    },
}
GET_DOC = operation(
    "get_document",
    title="Dokument lesen",
    schema=DOC_SCHEMA,
    data_class="confidential",
    resource={"type": "document", "id_field": "document_id"},
)
CHECK = operation(
    "check_access",
    title="Rechte prüfen",
    effect="check",
    schema=CHECK_SCHEMA,
    resource={"type": "document", "id_field": "resources"},
)
DOCS = entry("docs.archive", "mcp-docs", GET_DOC, CHECK, title="Archiv")
# A server whose catalog entry does not name `check_access`.
WIKI = entry("wiki.pages", "mcp-wiki", operation("search_pages", title="Seiten suchen"))
SERVERS = servers_of(parse_services(json.dumps(document(DOCS, WIKI)).encode()))
LIVE = [
    {"name": "get_document", "description": "Read a document.", "inputSchema": DOC_SCHEMA},
    {"name": "check_access", "description": "Check access.", "inputSchema": CHECK_SCHEMA},
]
# What anna and ben may read in the archive.
READABLE = {"anna": {"d-a", "d-ab"}, "ben": {"d-ab"}}


def secret() -> str:
    return "whsec_" + base64.b64encode(os.urandom(32)).decode()


CORE, API = secret(), secret()


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def answer(sub: str, tool: str, args: dict[str, Any]) -> dict[str, Any] | None:
    if tool != "check_access":
        return None
    return {
        "results": [
            {"type": r["type"], "id": r["id"], "allowed": r["id"] in READABLE.get(sub, set())}
            for r in args["resources"]
        ]
    }


class Rig:
    def __init__(self) -> None:
        self.kc = StandInKeycloak()
        self.docs = StandInToolServer("mcp-docs", *LIVE)
        self.docs.structured = answer
        self.wiki = StandInToolServer("mcp-wiki")
        self.now = 1_800_000_000.0
        self.tokens: list[str] = []
        self.grants = RegistryGrants(
            MemoryGrantStore(),
            SealedStore.with_new_master_key(),
            GateExchange(self.kc.client(), ISSUER, *GATE),
        )
        self.store = MemoryToolStore()
        servers = {"docs-archive": self.docs, "wiki-pages": self.wiki}

        def http(server: Any) -> httpx.AsyncClient:
            stand_in = servers[server.name]

            def handle(request: httpx.Request) -> httpx.Response:
                self.tokens.append(request.headers.get("authorization", ""))
                return stand_in.handler(request)

            return httpx.AsyncClient(transport=httpx.MockTransport(handle))

        self.servers = SERVERS
        self.link = ToolLink(
            lambda: self.servers,
            self.grants,
            self.store,
            http=http,
            clock=lambda: self.now,
        )
        app = FastAPI()
        add_gate_routes(app, self.grants, {"assist-core": CORE, "assist-api": API}, tools=self.link)
        self.app = app
        self.core, self.api = self.client("assist-core", CORE), self.client("assist-api", API)
        for person in ("ada", "anna", "ben"):
            run(self.api.grant(person, self.kc.code_for(person), "v", "http://a/cb"))

    def client(self, caller: str, key: str) -> GateClient:
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://g")
        return GateClient(http, caller=caller, secret=key)

    def check(self, person: str, *ids: str, server: str = "docs-archive") -> list[bool]:
        return list(run(self.core.tool_check(person, server, [("document", i) for i in ids])))


@pytest.mark.req("FA-54", "SE-02")
def test_check_access_answers_per_source_with_the_persons_own_token() -> None:
    r = Rig()
    assert r.check("anna", "d-a", "d-ab") == [True, True]
    assert r.check("ben", "d-a", "d-ab") == [False, True]
    checks = [(sub, args) for sub, tool, args in r.docs.calls if tool == "check_access"]
    # Only ids and the right go out: no content, no title.
    assert checks[0] == (
        "anna",
        {
            "resources": [{"type": "document", "id": "d-a"}, {"type": "document", "id": "d-ab"}],
            "right": "read",
        },
    )
    assert [sub for sub, _ in checks] == ["anna", "ben"]
    claims = jwt.decode(r.tokens[-1].removeprefix("Bearer "), options={"verify_signature": False})
    assert claims["aud"] == "mcp-docs" and claims["sub"] == "ben"
    # A check is no use of a tool: it needs no release and counts against no limit.
    day = "2027-01-15"
    assert run(r.store.used("anna", day)) == 0 and run(r.store.releases()) == {}


@pytest.mark.req("FA-54")
def test_a_revoked_right_is_seen_at_the_next_check() -> None:
    r = Rig()
    assert r.check("anna", "d-a") == [True]
    READABLE["anna"].discard("d-a")
    try:
        assert r.check("anna", "d-a") == [False]
    finally:
        READABLE["anna"].add("d-a")


@pytest.mark.req("FA-54", "AR-05")
def test_a_server_that_offers_no_check_cannot_confirm_a_source() -> None:
    r = Rig()
    for server in ("wiki-pages", "nowhere"):
        with pytest.raises(ToolError) as no:
            r.check("anna", "d-a", server=server)
        assert no.value.code == "ASSIST-TOOLS-UNKNOWN"
    assert r.wiki.calls == [] and r.wiki.lists == 0


@pytest.mark.req("FA-54", "FA-73")
def test_a_stopped_or_halted_server_confirms_nothing() -> None:
    r = Rig()
    r.servers = servers_of(
        parse_services(
            json.dumps(
                document(entry("docs.archive", "mcp-docs", GET_DOC, CHECK, state="stopped"))
            ).encode()
        )
    )
    with pytest.raises(ToolError) as no:
        r.check("anna", "d-a")
    assert no.value.code == "ASSIST-TOOLS-UNREACHABLE"
    r.servers = SERVERS

    async def halted(action: str) -> bool:
        return action == "tool.read:docs-archive"

    r.link.stopped = halted
    with pytest.raises(ToolError) as stopped:
        r.check("anna", "d-a")
    assert stopped.value.code == "ASSIST-GATE-STOPPED"
    assert r.docs.calls == []


@pytest.mark.req("FA-54")
@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"results": []},
        {"results": [{"type": "document", "id": "d-x", "allowed": True}]},
        {"results": [{"type": "document", "id": "d-a", "allowed": "yes"}]},
        {"results": [{"type": "document", "id": "d-a", "allowed": True, "title": "Vertrag"}]},
        {"results": [{"type": "document", "id": "d-a", "allowed": True}], "more": 1},
    ],
)
def test_an_answer_that_does_not_answer_the_question_confirms_nothing(
    bad: dict[str, Any] | None,
) -> None:
    r = Rig()
    r.docs.structured = lambda sub, tool, args: bad
    with pytest.raises(ToolError) as no:
        r.check("anna", "d-a")
    assert no.value.code == "ASSIST-TOOLS-PROTOCOL"


@pytest.mark.req("FA-54", "SE-24")
@pytest.mark.parametrize(
    "resources",
    [
        [],
        [["document", "d-a"]] * 101,
        [["document", "d a"]],
        [["document", ""]],
        [["document"]],
        [["document", 7]],
        "d-a",
    ],
)
def test_the_gate_takes_at_most_100_short_ids_and_nothing_else(resources: object) -> None:
    r = Rig()
    with pytest.raises(ToolError) as no:
        run(r.core._tools("check", "anna", server="docs-archive", resources=resources))
    assert no.value.code == "ASSIST-GATE-REQUEST"
    assert r.docs.calls == []


@pytest.mark.req("FA-54", "SE-21")
def test_only_the_core_may_ask_and_an_offer_names_the_resource_of_its_tool() -> None:
    r = Rig()
    with pytest.raises(ToolError) as no:
        run(r.api.tool_check("anna", "docs-archive", [("document", "d-a")]))
    assert no.value.code == "ASSIST-GATE-CALLER"
    run(r.api.tool_release("ada", "docs-archive", "get_document", scope=ALL, reads_only=True))
    [offer] = run(r.core.tool_offers("anna"))
    assert offer["resource"] == {"type": "document", "id_field": "document_id"}
    # `check_access` itself is never offered to the planner.
    assert all(t["tool"] != "check_access" for t in run(r.core.tool_offers("anna")))
