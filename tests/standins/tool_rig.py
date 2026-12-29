"""assist-gate between the platform catalog, the identity provider and tool servers.

Module-level rig: the kit's catalog reader on a file, stand-ins of the identity
provider and of two tool servers, and the gate's routes as assist-core and
assist-api call them. Every request that reaches a tool server is recorded with
the claims of its token, so a test can prove whose token arrived (ASS-29-A3).
The values are synthetic.
"""

from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
from typing import Any

import httpx
import jwt
from fastapi import FastAPI
from papaia_kit.catalog import ServicesReader

from app.auth.audit import GATE_WRITER, AuditLog
from app.auth.registry_grant import GateExchange, MemoryGrantStore, RegistryGrants
from app.auth.sealed import SealedStore
from app.core.catalog_tools import CatalogDirectory
from app.core.platform_tools import ALL
from app.core.room_checks import RoomCheckLimit
from app.services.gate_link import GateClient, add_gate_routes
from app.services.gate_occasions import OccasionLink
from app.services.gate_tools import MemoryToolStore, ToolLink
from standins.catalog import DOCS_SCHEMA, entry, operation, write
from standins.keycloak import GATE, ISSUER, StandInKeycloak
from standins.mcp import StandInToolServer
from standins.room_checks import SharedTallies

PERSONS = ("ada", "anna", "ben", "cem")
SEARCH_OP = operation("search_documents", title="Dokumente suchen", data_class="confidential")
NOTE_OP = operation("add_note", title="Notiz anfügen", effect="write")
DOCS = entry("docs.archive", "mcp-docs", SEARCH_OP, NOTE_OP, title="Archiv")
WIKI = entry("wiki.pages", "mcp-wiki", operation("search_pages", title="Seiten suchen"))
VECTORS = entry(
    "knowledge.vectors", "mcp-vectors", operation("search_vectors", title="Wissen suchen")
)
LIVE_SEARCH: dict[str, Any] = {
    "name": "search_documents",
    "description": "Search the archive.",
    "inputSchema": DOCS_SCHEMA,
}
LIVE_NOTE: dict[str, Any] = {
    "name": "add_note",
    "description": "Add a note.",
    "inputSchema": DOCS_SCHEMA,
}
LIVE_PAGES: dict[str, Any] = {
    "name": "search_pages",
    "description": "Search the wiki.",
    "inputSchema": DOCS_SCHEMA,
}
LIVE_VECTORS: dict[str, Any] = {
    "name": "search_vectors",
    "description": "Search the vector store.",
    "inputSchema": DOCS_SCHEMA,
}


def secret() -> str:
    return "whsec_" + base64.b64encode(os.urandom(32)).decode()


CORE, API = secret(), secret()


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Delegations:
    """The gate's store of delegations: an offline token per person and purpose."""

    def __init__(self, exchange: GateExchange) -> None:
        self.exchange = exchange
        self.held: dict[tuple[str, str], str] = {}

    async def subject(self, person: str, purpose: str) -> str | None:
        token = self.held.get((person, purpose))
        if token is None:
            return None
        new = await self.exchange.renew(token)
        self.held = {k: new.offline or t if t == token else t for k, t in self.held.items()}
        return new.access


class Rig:
    def __init__(self, path: Path, *entries: dict[str, Any], per_minute: int = 240) -> None:
        self.path = path / "services.json"
        if entries:
            write(self.path, *entries)
        self.now = 1_000.0
        self.reader = ServicesReader(self.path, clock=lambda: self.now)
        self.kc = StandInKeycloak()
        self.docs = StandInToolServer("mcp-docs", LIVE_SEARCH, LIVE_NOTE)
        self.wiki = StandInToolServer("mcp-wiki", LIVE_PAGES)
        self.vectors = StandInToolServer("mcp-vectors", LIVE_VECTORS)
        self.tokens: list[str] = []
        # The claims of every token that reached a tool server, in order.
        self.claims: list[dict[str, Any]] = []
        # The same claims with the audience of the stand-in that received them.
        self.received: list[tuple[str, dict[str, Any]]] = []
        self.audit: list[dict[str, Any]] = []
        self.grants = RegistryGrants(
            MemoryGrantStore(),
            SealedStore.with_new_master_key(),
            GateExchange(self.kc.client(), ISSUER, *GATE),
        )
        self.store = MemoryToolStore()
        self.delegations = Delegations(self.grants.exchange)
        # The tally of rights checks per room and minute the gate's workers share.
        self.tallies = SharedTallies()
        servers = {
            "docs-archive": self.docs,
            "wiki-pages": self.wiki,
            "knowledge-vectors": self.vectors,
        }

        def http(server: Any) -> httpx.AsyncClient:
            stand_in = servers[server.name]

            def handle(request: httpx.Request) -> httpx.Response:
                bearer = request.headers.get("authorization", "")
                self.tokens.append(bearer)
                claims = jwt.decode(
                    bearer.removeprefix("Bearer "), options={"verify_signature": False}
                )
                self.claims.append(claims)
                self.received.append((stand_in.audience, claims))
                return stand_in.handler(request)

            return httpx.AsyncClient(transport=httpx.MockTransport(handle))

        directory = CatalogDirectory(self.reader)
        self.link = ToolLink(
            directory,
            self.grants,
            self.store,
            http=http,
            clock=lambda: self.now,
            audit=AuditLog(writer=GATE_WRITER, emit=self.audit.append),
            delegations=self.delegations,
            listed=directory.listed,
            room_limit=RoomCheckLimit(self.tallies, per_minute, clock=lambda: self.now),
        )
        self.occasions = OccasionLink(self.link, self.delegations, self.grants.exchange)
        app = FastAPI()
        add_gate_routes(
            app,
            self.grants,
            {"assist-core": CORE, "assist-api": API},
            tools=self.link,
            occasions=self.occasions,
        )
        self.app = app
        self.core, self.api = self.client("assist-core", CORE), self.client("assist-api", API)
        for person in PERSONS:
            self.give(person)

    def give(self, person: str) -> None:
        """The person grants the gate her standing grant (ADR 0027)."""
        run(self.api.grant(person, self.kc.code_for(person), "v", "http://a/cb"))

    def delegate(self, person: str, purpose: str) -> None:
        """The person grants a delegation with a purpose at the gate (ADR 0039)."""
        offline = f"off-{purpose}-{person}"
        self.kc.offline[offline] = person
        self.delegations.held[(person, purpose)] = offline

    def client(self, caller: str, key: str) -> GateClient:
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://g")
        return GateClient(http, caller=caller, secret=key)

    def catalog(self, *entries: dict[str, Any]) -> None:
        """The core renders a new catalog; the reader looks again after at most 30 s."""
        write(self.path, *entries)
        self.now += 31

    def offers(self, person: str) -> list[str]:
        return [f"{t['server']}__{t['tool']}" for t in run(self.core.tool_offers(person))]

    def ask(self, person: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        [offer] = [t for t in run(self.core.tool_offers(person)) if t["tool"] == "search_documents"]
        return dict(
            run(
                self.core.tool_call(
                    person, offer["server"], offer["tool"], offer["pin"], args or {"query": "D-a"}
                )
            )
        )

    def only_persons(self) -> None:
        """Every token at a tool server was a person's, for that one server, from the gate.

        No service account, no second audience, no other issuer or party: a
        token without the subject of a person fails here (ASS-29-A5).
        """
        assert len(self.received) == len(self.claims)
        for audience, claims in self.received:
            sub, aud = claims.get("sub"), claims.get("aud")
            assert sub in PERSONS, sub
            # Exactly the audience of the server that received it, as one string.
            assert aud == audience, (aud, audience)
            assert claims.get("azp") == GATE[0] and claims.get("iss") == ISSUER
            assert "service-account" not in str(claims.get("preferred_username", ""))


def subjects(server: StandInToolServer) -> list[str]:
    return [sub for sub, _, _ in server.calls]


# -- writing tools behind a card (ASS-30, PLT-72; ADR 0055) ----------------------

ID_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["document_id"],
    "properties": {"document_id": {"type": "string", "maxLength": 64}},
}
TAG_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["document_id", "tag"],
    "properties": {
        "document_id": {"type": "string", "maxLength": 64},
        "tag": {"type": "string", "title": "Neues Schlagwort", "maxLength": 80},
    },
}
DOC = {"type": "document", "id_field": "document_id"}
GET_OP = operation("get_document", title="Dokument lesen", schema=ID_SCHEMA, resource=DOC)
TAG_OP = operation("set_tag", title="Schlagwort setzen", effect="write", schema=TAG_SCHEMA)
ARCHIVE = entry("docs.archive", "mcp-docs", GET_OP, TAG_OP, title="Archiv")
TAG = {"document_id": "D-a", "tag": "Steuerpruefung-2026"}


def archive(tmp_path: Path) -> Rig:
    """Archive with "Schlagwort setzen" declared as writing and released for everyone."""
    r = Rig(tmp_path, ARCHIVE)
    r.docs.tools = [
        {"name": "get_document", "description": "Read.", "inputSchema": ID_SCHEMA},
        {"name": "set_tag", "description": "Tag.", "inputSchema": TAG_SCHEMA},
    ]
    r.docs.structured = lambda sub, tool, args: (
        {"title": "Vertrag Anna"} if tool == "get_document" else None
    )
    # The archive lets everyone read D-a, but only anna tag it.
    r.docs.refusal = lambda sub, tool, args: (
        None if sub == "anna" or tool == "get_document" else "forbidden_or_not_found"
    )
    run(r.api.tool_release("ada", "docs-archive", "set_tag", scope=ALL, reads_only=False))
    return r


def offered_tag(r: Rig, person: str) -> dict[str, Any]:
    [offer] = [t for t in run(r.core.tool_offers(person)) if t["tool"] == "set_tag"]
    return dict(offer)
