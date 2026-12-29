"""assist-gate towards the archive for rules on an occasion (F-ASS-13, d&a 2.8; ADR 0047).

Every request uses the person's delegation `assist.event` (ADR 0039): the
gate opens it, refreshes it and exchanges it for a token with her `sub` and
exactly the one audience of the archive's tool server (ASS-15-A6). There is
no service account on this way; without the delegation the answer is "held"
and the archive is not asked at all (ASS-15-A5).

Only reading operations the platform catalog names for the server are used:
`search_documents` for new documents, `get_document_metadata` to check at
delivery that she may still read one, and the three lists of names for the
form. What comes back are ids, names and times; no content of a document
leaves the gate. The archive answers with what the person may read, so a
document only another person sees never reaches assist-api (ASS-15-A2).

assist-api reaches these calls over the signed internal link (`gate_link`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
import jsonschema
from fastapi.responses import JSONResponse, Response

from app.auth.registry_grant import GrantMissingError
from app.auth.step_token import StepTokenError
from app.connectors.mcp_client import ToolServerError
from app.core.occasions import (
    CATALOG_ID,
    KINDS,
    MARKER_MAX,
    OPERATION,
    PURPOSE,
    RESOURCE_ID,
    Event,
    Names,
    Occasion,
    OccasionGoneError,
    OccasionHeldError,
    parse_occasion,
)
from app.core.platform_tools import Server, ToolError, strict
from app.core.reminders import ReminderError, stamp

CHECK_TOOL = "get_document_metadata"
LISTS = {
    "correspondent": "list_correspondents",
    "document_type": "list_document_types",
    "tag": "list_tags",
}
# The answer when the catalog no longer names the rule's entry (ASS-28-A6).
GONE = "ASSIST-OCCASION-GONE"
# Newest first; one page per check is enough for an interval of minutes.
PAGE = 100
NAMES_MAX = 2000
NAME_MAX = 128


class Delegated(Protocol):
    """The tool servers of the catalog, called with a token the caller brings."""

    @property
    def servers(self) -> dict[str, Server]: ...

    def names_entry(self, catalog_id: str) -> bool | None: ...

    async def delegated(
        self, spec: Server, token: str, tool: str, args: dict[str, Any]
    ) -> dict[str, Any]: ...


class Offline(Protocol):
    async def subject(self, person: str, purpose: str) -> str | None: ...


class Stepper(Protocol):
    async def step(
        self, subject: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, float]: ...


def _rows(result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    shaped = result.get("structuredContent")
    rows = shaped.get("results") if isinstance(shaped, Mapping) else None
    if not isinstance(rows, list):
        raise ToolServerError("ASSIST-TOOLS-PROTOCOL")
    return [r for r in rows if isinstance(r, Mapping)]


def _when(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at.astimezone(UTC) if at.tzinfo is not None else None


def _event(row: Mapping[str, Any], occasion: Occasion) -> Event | None:
    """A document of the page that meets the condition and is newer than the watermark."""
    rid, at = row.get("id"), _when(row.get("added"))
    if type(rid) is not int or at is None or at <= occasion.watermark:
        return None
    c = occasion.condition
    if row.get("correspondent") != c.correspondent_id:
        return None
    if c.document_type_id is not None and row.get("document_type") != c.document_type_id:
        return None
    tags = row.get("tags")
    if c.tag_id is not None and (not isinstance(tags, list) or c.tag_id not in tags):
        return None
    changed = _when(row.get("modified")) or at
    event = Event(occasion.catalog_id, str(rid), at, stamp(changed)[:MARKER_MAX])
    return event if RESOURCE_ID.fullmatch(event.resource_id) else None


class OccasionLink:
    def __init__(self, tools: Delegated, delegations: Offline, exchange: Stepper) -> None:
        self.tools, self.delegations, self.exchange = tools, delegations, exchange

    def _server(self, catalog_id: str) -> Server:
        spec = next((s for s in self.tools.servers.values() if s.entry_id == catalog_id), None)
        if spec is None:
            if self.tools.names_entry(catalog_id) is False:
                # A valid catalog no longer names the entry: its add-on was removed (ASS-28-A6).
                raise OccasionGoneError
            # No valid catalog yet, or the entry is named but cannot be used now
            # (a clash of names): unreachable, the job stays.
            raise ToolError("ASSIST-TOOLS-UNREACHABLE")
        if not spec.running:
            raise ToolError("ASSIST-TOOLS-UNREACHABLE")
        return spec

    async def _token(self, person: str, spec: Server) -> str:
        """The person's own token for this one server, from her delegation only.

        An identity provider that does not answer takes nothing from the delegation:
        the job stays, as with a server that is not reached.
        """
        try:
            subject = await self.delegations.subject(person, PURPOSE)
            if subject is None:
                raise OccasionHeldError
            raw, _ = await self.exchange.step(subject, person, spec.audience, spec.scope)
        except GrantMissingError as exc:
            if exc.code == "ASSIST-GRANT-IDP":
                raise ToolError("ASSIST-TOOLS-UNREACHABLE") from None
            raise OccasionHeldError from None
        except StepTokenError:
            raise OccasionHeldError from None  # a token that breaks the rules is never sent
        return raw

    async def _call(
        self, person: str, catalog_id: str, tool: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        spec = self._server(catalog_id)
        op = spec.operation(tool)
        if op is None or not op.reads:
            raise ToolError("ASSIST-TOOLS-NOT-RELEASED")
        try:
            jsonschema.validate(args, strict(op.input_schema))
        except jsonschema.ValidationError:
            raise ToolError("ASSIST-TOOL-ARGUMENTS") from None
        token = await self._token(person, spec)
        return await self.tools.delegated(spec, token, tool, args)

    async def search(self, person: str, occasion: Occasion) -> list[Event]:
        args = {"ordering": "-added", "page_size": PAGE}
        result = await self._call(person, occasion.catalog_id, OPERATION, args)
        found = (_event(row, occasion) for row in _rows(result))
        return [e for e in found if e is not None]

    async def visible(self, person: str, catalog_id: str, resource_id: str) -> bool:
        """Whether the person may read the document now; an unreachable archive raises."""
        if not RESOURCE_ID.fullmatch(resource_id):
            return False
        try:
            await self._call(person, catalog_id, CHECK_TOOL, {"id": int(resource_id)})
        except ToolServerError as exc:
            if exc.code == "ASSIST-TOOLS-UNREACHABLE":
                raise
            return False
        return True

    async def names(self, person: str, catalog_id: str) -> dict[str, dict[int, str]]:
        """Correspondents, document types and tags as the archive lists them for her."""
        out: dict[str, dict[int, str]] = {}
        for kind, tool in LISTS.items():
            listed: dict[int, str] = {}
            for row in _rows(await self._call(person, catalog_id, tool, {}))[:NAMES_MAX]:
                rid, name = row.get("id"), row.get("name")
                if type(rid) is int and isinstance(name, str) and 0 < len(name) <= NAME_MAX:
                    listed[rid] = name
            out[kind] = listed
        return out


_Handler = Callable[[dict[str, Any]], Awaitable[Response]]


def occasion_routes(
    link: OccasionLink, refused: Callable[[str, int], Response]
) -> dict[str, _Handler]:
    """The calls of assist-api; every field is checked, unknown fields are refused."""

    def guarded(call: _Handler) -> _Handler:
        async def handle(data: dict[str, Any]) -> Response:
            try:
                return await call(data)
            except OccasionHeldError:
                return refused("ASSIST-OCCASION-HELD", 409)
            except OccasionGoneError:
                return refused(GONE, 410)
            except ToolError as exc:
                return refused(exc.code, 502)

        return handle

    def catalog(data: dict[str, Any]) -> bool:
        value = data.get("catalog_id")
        return isinstance(value, str) and CATALOG_ID.fullmatch(value) is not None

    async def search(data: dict[str, Any]) -> Response:
        if set(data) != {"person", "occasion"}:
            return refused("ASSIST-GATE-REQUEST", 400)
        try:
            occasion = parse_occasion(data["occasion"])
        except ReminderError:
            return refused("ASSIST-GATE-REQUEST", 400)
        events = await link.search(data["person"], occasion)
        return JSONResponse(
            {
                "events": [
                    {"resource_id": e.resource_id, "at": stamp(e.at), "marker": e.marker}
                    for e in events
                ]
            }
        )

    async def visible(data: dict[str, Any]) -> Response:
        rid = data.get("resource_id")
        if set(data) != {"person", "catalog_id", "resource_id"} or not catalog(data):
            return refused("ASSIST-GATE-REQUEST", 400)
        if not isinstance(rid, str) or not RESOURCE_ID.fullmatch(rid):
            return refused("ASSIST-GATE-REQUEST", 400)
        shown = await link.visible(data["person"], data["catalog_id"], rid)
        return JSONResponse({"visible": shown})

    async def names(data: dict[str, Any]) -> Response:
        if set(data) != {"person", "catalog_id"} or not catalog(data):
            return refused("ASSIST-GATE-REQUEST", 400)
        listed = await link.names(data["person"], data["catalog_id"])
        return JSONResponse(
            {k: [{"id": i, "name": n} for i, n in v.items()] for k, v in listed.items()}
        )

    return {
        "/internal/occasion/search": guarded(search),
        "/internal/occasion/visible": guarded(visible),
        "/internal/occasion/names": guarded(names),
    }


class _Signed(Protocol):
    async def _call(self, path: str, data: dict[str, Any]) -> httpx.Response: ...


def _refusal(r: httpx.Response) -> None:
    code = r.json().get("code", "") if r.content else ""
    if r.status_code == httpx.codes.CONFLICT and code == "ASSIST-OCCASION-HELD":
        raise OccasionHeldError
    if r.status_code == httpx.codes.GONE and code == GONE:
        raise OccasionGoneError
    raise ToolError("ASSIST-TOOLS-UNREACHABLE")


class OccasionCalls:
    """assist-api's side of the calls, mixed into the gate client (its signed `_call`)."""

    async def occasion_search(self: _Signed, person: str, occasion: Occasion) -> list[Event]:
        r = await self._call(
            "/internal/occasion/search", {"person": person, "occasion": occasion.as_dict()}
        )
        if r.status_code != httpx.codes.OK:
            _refusal(r)
        out = []
        for row in r.json().get("events", []):
            at = _when(str(row.get("at", "")).replace("Z", "+00:00"))
            rid, marker = row.get("resource_id"), row.get("marker")
            if at is None or not isinstance(rid, str) or not isinstance(marker, str):
                raise ToolError("ASSIST-TOOLS-UNREACHABLE")
            out.append(Event(occasion.catalog_id, rid, at, marker))
        return out

    async def occasion_visible(self: _Signed, person: str, event: Event) -> bool:
        r = await self._call(
            "/internal/occasion/visible",
            {"person": person, "catalog_id": event.catalog_id, "resource_id": event.resource_id},
        )
        if r.status_code != httpx.codes.OK:
            _refusal(r)
        return r.json().get("visible") is True

    async def occasion_names(self: _Signed, person: str, catalog_id: str) -> Names:
        r = await self._call(
            "/internal/occasion/names", {"person": person, "catalog_id": catalog_id}
        )
        if r.status_code != httpx.codes.OK:
            _refusal(r)
        body = r.json()
        return {
            kind: {
                row["id"]: row["name"]
                for row in body.get(kind, [])
                if type(row.get("id")) is int and isinstance(row.get("name"), str)
            }
            for kind in KINDS
        }


class OccasionGate(Protocol):
    async def occasion_search(self, person: str, occasion: Occasion) -> list[Event]: ...

    async def occasion_visible(self, person: str, event: Event) -> bool: ...

    async def occasion_names(self, person: str, catalog_id: str) -> Names: ...


class GateSource:
    """The `Source` of `app.core.occasions` over the gate client of assist-api."""

    def __init__(self, gate: OccasionGate) -> None:
        self.gate = gate

    async def search(self, person: str, occasion: Occasion) -> list[Event]:
        return await self.gate.occasion_search(person, occasion)

    async def visible(self, person: str, event: Event) -> bool:
        return await self.gate.occasion_visible(person, event)
