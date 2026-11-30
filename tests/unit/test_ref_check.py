"""A linked source is checked at the gate before a reminder delivers it (ASS-17-A2, A3; F-ASS-15).

The reference names an entry of the platform catalog, the kind of resource and
its id. At delivery assist-api asks assist-gate whether the person may open it
now; the gate asks the source's tool server with `check_access` and the
person's own exchanged token, nothing else (ISB-P14). The address comes from
the catalog: `public_url` of a surface of the same add-on joined with its
target for that kind of resource. Allowed: the line carries the link. Denied,
unreachable or too slow: the fixed notice, never the id.

Checked against stand-ins of the identity provider, the gate's link and a
tool server, not on a live system.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import jwt
import pytest
from fastapi import FastAPI
from papaia_kit.catalog import Catalog, parse_services
from standins.catalog import document, entry, operation, surface
from standins.keycloak import GATE, ISSUER, StandInKeycloak
from standins.mcp import StandInToolServer

from app.auth.registry_grant import GateExchange, MemoryGrantStore, RegistryGrants
from app.auth.sealed import SealedStore
from app.channels.web import MemoryWebChat
from app.core.catalog_tools import servers_of
from app.core.delivery import Delivery, Ref
from app.core.platform_tools import ToolError
from app.core.ref_links import link_of
from app.core.reminders import Job, MemoryReminders, deliver
from app.services.gate_link import GateClient, add_gate_routes
from app.services.gate_refs import GateRefCheck
from app.services.gate_tools import MemoryToolStore, ToolLink

CHECK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["resources", "right"],
    "properties": {
        "resources": {"type": "array", "maxItems": 100},
        "right": {"enum": ["read", "write", "delete"]},
    },
}
DOC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["document_id"],
    "properties": {"document_id": {"type": "string", "maxLength": 64}},
}
GET_DOC = operation(
    "get_document",
    schema=DOC_SCHEMA,
    data_class="confidential",
    resource={"type": "document", "id_field": "document_id"},
)
CHECK = operation(
    "check_access",
    effect="check",
    schema=CHECK_SCHEMA,
    resource={"type": "document", "id_field": "resources"},
)
ARCHIVE_UI = surface(
    "archive", "https://archive.example.org", targets={"document": "/documents/{id}"}
)
DOCS = entry("docs.archive", "mcp-docs", GET_DOC, CHECK, title="Archiv", ui=[ARCHIVE_UI])
# A server whose catalog entry does not name `check_access`.
WIKI = entry(
    "wiki.pages",
    "mcp-wiki",
    operation("search_pages"),
    ui=[surface("wiki", "https://wiki.example.org", targets={"page": "/p/{id}"})],
)
CATALOG = parse_services(json.dumps(document(DOCS, WIKI)).encode())
LIVE = [
    {"name": "get_document", "description": "Read a document.", "inputSchema": DOC_SCHEMA},
    {"name": "check_access", "description": "Check access.", "inputSchema": CHECK_SCHEMA},
]
# What anna and ben may read in the archive now.
READABLE = {"anna": {"d-ab"}, "ben": set()}
D_AB = Ref("docs.archive", "document", "d-ab")
DUE = datetime(2026, 11, 20, 21, 0, tzinfo=UTC)
NOTICE = "Eine verknüpfte Quelle ist für Sie nicht mehr zugänglich."
LINE = "Verknüpfte Quelle: https://archive.example.org/documents/d-ab"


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


def _catalog(*entries: dict[str, Any]) -> Catalog:
    return parse_services(json.dumps(document(*entries)).encode())


# --- the address from the catalog ----------------------------------------------------


def test_the_link_is_the_public_address_of_the_surface_with_its_target() -> None:
    assert link_of(CATALOG, D_AB) == "https://archive.example.org/documents/d-ab"


def test_a_surface_of_another_entry_of_the_same_add_on_gives_the_link() -> None:
    mcp = entry("docs.archive", "mcp-docs", GET_DOC, CHECK)
    ui = entry("docs.web", "mcp-docsweb", kind="ui", ui=[ARCHIVE_UI])
    other = entry(
        "other.web",
        "mcp-other",
        kind="ui",
        ui=[surface("other", "https://evil.example.org", targets={"document": "/d/{id}"})],
    )
    assert link_of(_catalog(other, mcp, ui), D_AB) == ("https://archive.example.org/documents/d-ab")


def test_an_id_is_encoded_as_one_path_segment() -> None:
    ref = Ref("docs.archive", "document", "a:b.c")
    assert link_of(CATALOG, ref) == "https://archive.example.org/documents/a%3Ab.c"


@pytest.mark.parametrize(
    "ref",
    [
        Ref("nowhere", "document", "d-ab"),  # no such entry
        Ref("docs.archive", "invoice", "d-ab"),  # no target for that kind
        Ref("docs.archive", "document", ".."),  # would leave the target
        Ref("docs.archive", "document", "."),
    ],
)
def test_without_a_target_for_the_reference_there_is_no_link(ref: Ref) -> None:
    assert link_of(CATALOG, ref) is None


def test_a_stopped_surface_or_no_catalog_gives_no_link() -> None:
    stopped = entry("docs.archive", "mcp-docs", GET_DOC, CHECK, state="stopped", ui=[ARCHIVE_UI])
    assert link_of(_catalog(stopped), D_AB) is None
    assert link_of(None, D_AB) is None


def test_a_target_with_two_placeholders_is_not_filled_with_one_id() -> None:
    two = surface("archive", "https://archive.example.org", targets={"document": "/d/{id}/{v}"})
    assert link_of(_catalog(entry("docs.archive", "mcp-docs", CHECK, ui=[two])), D_AB) is None


# --- delivery through the gate ---------------------------------------------------------


class Rig:
    """assist-api delivers; assist-gate checks with the person's token at the tool server."""

    def __init__(self, *, timeout_s: float = 2.0) -> None:
        self.kc = StandInKeycloak()
        self.docs = StandInToolServer("mcp-docs", *LIVE)
        self.docs.structured = answer
        self.tokens: list[str] = []
        self.grants = RegistryGrants(
            MemoryGrantStore(),
            SealedStore.with_new_master_key(),
            GateExchange(self.kc.client(), ISSUER, *GATE),
        )

        def http(server: Any) -> httpx.AsyncClient:
            del server

            def handle(request: httpx.Request) -> httpx.Response:
                self.tokens.append(request.headers.get("authorization", ""))
                return self.docs.handler(request)

            return httpx.AsyncClient(transport=httpx.MockTransport(handle))

        self.link = ToolLink(lambda: servers_of(CATALOG), self.grants, MemoryToolStore(), http=http)
        app = FastAPI()
        add_gate_routes(app, self.grants, {"assist-core": CORE, "assist-api": API}, tools=self.link)
        self.app = app
        self.api = self.client("assist-api", API)
        self.core = self.client("assist-core", CORE)
        for person in ("anna", "ben"):
            run(self.api.grant(person, self.kc.code_for(person), "v", "http://a/cb"))
        self.refs = GateRefCheck(self.api, lambda: CATALOG, timeout_s=timeout_s)

    def client(
        self, caller: str, key: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> GateClient:
        http = httpx.AsyncClient(
            transport=transport or httpx.ASGITransport(app=self.app), base_url="http://g"
        )
        return GateClient(http, caller=caller, secret=key)

    def checks(self) -> list[tuple[str, str, Any]]:
        return [c for c in self.docs.calls if c[1] == "check_access"]


def deliver_one(refs: Any, person: str = "anna", ref: Ref = D_AB) -> str:
    """Create a reminder with one reference, let it fall due, return the chat line."""
    store, chat = MemoryReminders(), MemoryWebChat()

    async def free(owner: str) -> bool:
        del owner
        return False

    async def go() -> str:
        await store.create(
            person, "Rechnung Y prüfen", DUE, "Europe/Berlin", max_active=10, refs=(ref,)
        )

        async def send(job: Job) -> bool:
            await deliver(store, chat, job, now=DUE, stopped=free, delivery=Delivery(refs=refs))
            return True

        await store.fire_due(DUE, send)
        (line,) = await chat.lines(person)
        return line.text

    return str(run(go()))


@pytest.mark.req("FA-41", "SE-13")
def test_allowed_the_line_carries_the_link_checked_with_the_persons_own_token() -> None:
    # ASS-17-A3: the link, checked with anna's token at the moment of delivery.
    r = Rig()
    assert deliver_one(r.refs) == "Erinnerung: Rechnung Y prüfen\n" + LINE
    [(sub, _, args)] = r.checks()
    assert sub == "anna"
    assert args == {"resources": [{"type": "document", "id": "d-ab"}], "right": "read"}
    claims = jwt.decode(r.tokens[-1].removeprefix("Bearer "), options={"verify_signature": False})
    assert claims["sub"] == "anna" and claims["aud"] == "mcp-docs"
    # Only `check_access` (ISB-P14): no read of the document, so no title, no content.
    assert [tool for _, tool, _ in r.docs.calls] == ["check_access"]


@pytest.mark.req("FA-41", "SE-13")
def test_denied_the_line_carries_the_fixed_notice_and_nothing_of_the_source() -> None:
    # ASS-17-A2: ben may not read D-ab; the check is made with his token.
    r = Rig()
    line = deliver_one(r.refs, person="ben")
    assert line == "Erinnerung: Rechnung Y prüfen\n" + NOTICE
    assert "d-ab" not in line and "archive" not in line
    assert [sub for sub, _, _ in r.checks()] == ["ben"]


@pytest.mark.req("FA-41")
def test_a_right_revoked_after_creation_is_seen_at_delivery() -> None:
    r = Rig()
    READABLE["anna"].discard("d-ab")
    try:
        assert deliver_one(r.refs).endswith(NOTICE)
    finally:
        READABLE["anna"].add("d-ab")
    assert deliver_one(r.refs).endswith(LINE)


class Unreachable(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("gate down", request=request)


class Slow(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1.0)
        return await self.inner.handle_async_request(request)


@pytest.mark.req("FA-41", "SE-13")
def test_an_unreachable_gate_counts_as_denied() -> None:
    r = Rig()
    refs = GateRefCheck(r.client("assist-api", API, Unreachable()), lambda: CATALOG)
    assert deliver_one(refs).endswith(NOTICE)
    assert run(refs.link("anna", D_AB)) is None


@pytest.mark.req("FA-41", "SE-13")
def test_a_gate_that_does_not_answer_in_time_counts_as_denied() -> None:
    r = Rig()
    slow = r.client("assist-api", API, Slow(httpx.ASGITransport(app=r.app)))
    refs = GateRefCheck(slow, lambda: CATALOG, timeout_s=0.05)
    assert deliver_one(refs).endswith(NOTICE)


@pytest.mark.req("FA-41")
@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: setattr(r.docs, "down", True),  # tool server unreachable
        lambda r: setattr(r.docs, "structured", lambda sub, tool, args: {"results": []}),
        lambda r: setattr(  # the answer is not about the asked resource
            r.docs,
            "structured",
            lambda sub, tool, args: {
                "results": [{"type": "document", "id": "d-x", "allowed": True}]
            },
        ),
    ],
)
def test_a_failing_or_wrong_answer_of_the_tool_server_counts_as_denied(
    mutate: Callable[[Rig], None],
) -> None:
    r = Rig()
    mutate(r)
    assert deliver_one(r.refs).endswith(NOTICE)


@pytest.mark.req("FA-41", "AR-05")
def test_a_source_whose_server_offers_no_check_is_never_linked() -> None:
    r = Rig()
    page = Ref("wiki.pages", "page", "p-1")
    assert deliver_one(r.refs, ref=page).endswith(NOTICE)
    assert r.docs.calls == []


@pytest.mark.req("FA-41")
def test_without_a_link_in_the_catalog_the_gate_is_not_asked() -> None:
    r = Rig()
    assert deliver_one(r.refs, ref=Ref("docs.archive", "invoice", "d-ab")).endswith(NOTICE)
    assert r.docs.calls == []


# --- the gate's call ---------------------------------------------------------------


@pytest.mark.req("FA-54", "SE-21")
def test_only_assist_api_may_ask_about_a_reference() -> None:
    r = Rig()
    with pytest.raises(ToolError) as no:
        run(r.core.ref_allowed("anna", D_AB))
    assert no.value.code == "ASSIST-GATE-CALLER"
    assert run(r.api.ref_allowed("anna", D_AB)) is True
    assert run(r.api.ref_allowed("ben", D_AB)) is False


@pytest.mark.req("FA-54", "SE-24")
@pytest.mark.parametrize(
    "body",
    [
        {"catalog_id": "docs.archive", "resource_type": "document"},
        {
            "catalog_id": "docs.archive",
            "resource_type": "document",
            "resource_id": "d-ab",
            "right": "write",
        },
        {"catalog_id": "Docs", "resource_type": "document", "resource_id": "d-ab"},
        {"catalog_id": "docs.archive", "resource_type": "doc ument", "resource_id": "d-ab"},
        {"catalog_id": "docs.archive", "resource_type": "document", "resource_id": "d ab"},
        {"catalog_id": "docs.archive", "resource_type": "document", "resource_id": "x" * 129},
        {"catalog_id": "docs.archive", "resource_type": "document", "resource_id": 7},
    ],
)
def test_the_gate_takes_exactly_one_well_formed_reference(body: dict[str, Any]) -> None:
    r = Rig()
    reply = run(r.api._call("/internal/refs/check", {"person": "anna", **body}))
    assert reply.status_code == 400
    assert reply.json() == {"code": "ASSIST-GATE-REQUEST"}
    assert r.docs.calls == []


@pytest.mark.req("FA-54")
def test_an_unknown_catalog_entry_is_refused_without_a_call() -> None:
    r = Rig()
    with pytest.raises(ToolError) as no:
        run(r.api.ref_allowed("anna", Ref("nowhere", "document", "d-ab")))
    assert no.value.code == "ASSIST-TOOLS-UNKNOWN"
    assert r.docs.calls == []


# --- wiring of assist-api ------------------------------------------------------------


@pytest.mark.req("FA-41")
def test_assist_api_checks_references_at_the_gate_when_gate_and_catalog_are_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from app.services import main as entry  # noqa: PLC0415

    monkeypatch.setenv("ASSIST_OIDC_ISSUER", "https://kc/realms/r")
    for k in ("ASSIST_WEB_CLIENT_ID", "ASSIST_PLANNER_MODEL", "ASSIST_FITNESS_DIR"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("ASSIST_GATE_URL", raising=False)
    assert entry.installation_from_env().delivery.refs is None
    services = tmp_path / "services.json"
    services.write_text(json.dumps(document(DOCS)), encoding="utf-8")
    monkeypatch.setenv("ASSIST_PLATFORM_CATALOG", str(services))
    monkeypatch.setenv("ASSIST_GATE_URL", "http://assist-gate:8080")
    monkeypatch.setenv("ASSIST_GATE_API_SECRET", API)
    monkeypatch.setenv("ASSIST_PUBLIC_URL", "https://assistant.example.org")
    refs = entry.installation_from_env().delivery.refs
    assert isinstance(refs, GateRefCheck)
    assert isinstance(refs.gate, GateClient) and refs.gate.caller == "assist-api"
    assert link_of(refs.catalog(), D_AB) == "https://archive.example.org/documents/d-ab"
