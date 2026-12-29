"""The check of a linked source at delivery, through assist-gate (ASS-17-A2, A3; F-ASS-15 no. 6).

A reminder delivers a reference `{catalog_id, resource_type, resource_id}`,
never content. When it falls due, assist-api asks assist-gate over the signed
internal link whether the person may open the source now. The gate finds the
tool server of that catalog entry and calls its standard operation
`check_access` with the person's own exchanged token, nothing else (ISB-P14):
an id goes out, allowed or not comes back, no title and no content.

assist-api builds the address from the catalog (`app.core.ref_links`) and
delivers it only when the gate said yes. A refusal, an unreachable gate or one
that does not answer within `REF_TIMEOUT_S` count as no: the delivery then
shows the fixed notice instead (fail closed).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import httpx
from fastapi.responses import JSONResponse, Response
from papaia_kit.catalog import Catalog

from app.auth.registry_grant import GrantMissingError
from app.core.delivery import Ref, parse_refs
from app.core.memory import is_resource
from app.core.platform_tools import ToolError
from app.core.ref_links import link_of

PATH = "/internal/refs/check"
# Longest wait for the gate's answer at delivery; then the source counts as closed.
REF_TIMEOUT_S = 5.0
_FIELDS = frozenset({"person", "catalog_id", "resource_type", "resource_id"})
LOG = logging.getLogger("assist.refs")

_Handler = Callable[[dict[str, Any]], Awaitable[Response]]


class Checker(Protocol):
    """The gate's tool link: `check_access` with the person's token (`ToolLink.check`)."""

    @property
    def servers(self) -> dict[str, Any]: ...

    async def check(
        self, person: str, server: str, resources: list[tuple[str, str]]
    ) -> list[bool]: ...


def _ref(data: dict[str, Any]) -> Ref | None:
    """Exactly the person and one reference of the three parts; None otherwise."""
    if set(data) != _FIELDS:
        return None
    try:
        (ref,) = parse_refs([{k: data[k] for k in _FIELDS - {"person"}}])
    except ValueError:
        return None
    return ref


def ref_routes(tools: Checker, refused: Callable[[str, int], Response]) -> dict[str, _Handler]:
    """The call of assist-api; every field is checked, unknown fields are refused."""

    async def check(data: dict[str, Any]) -> Response:
        ref = _ref(data)
        if ref is None:
            return refused("ASSIST-GATE-REQUEST", 400)
        server = next(
            (s.name for s in tools.servers.values() if s.entry_id == ref.catalog_id), None
        )
        if server is None:
            return refused("ASSIST-TOOLS-UNKNOWN", 409)
        try:
            (allowed,) = await tools.check(
                data["person"], server, [(ref.resource_type, ref.resource_id)]
            )
        except GrantMissingError as exc:
            return refused(exc.code, 404)
        except ToolError as exc:
            return refused(exc.code, 409)
        return JSONResponse({"allowed": allowed is True})

    return {PATH: check}


class _Signed(Protocol):
    async def _call(self, path: str, data: dict[str, Any]) -> httpx.Response: ...


class RefCalls:
    """assist-api's side of the call, mixed into the gate client (its signed `_call`)."""

    async def ref_allowed(self: _Signed, person: str, ref: Ref) -> bool:
        """Whether the person may open the source now; a refusal raises ToolError."""
        try:
            r = await self._call(PATH, {"person": person, **ref.to_json()})
        except GrantMissingError as exc:
            raise ToolError(exc.code) from None
        body = r.json() if r.content else {}
        if r.status_code != httpx.codes.OK:
            code = body.get("code") if isinstance(body, dict) else None
            raise ToolError(str(code or "ASSIST-TOOLS-REFUSED"))
        allowed = body.get("allowed") if isinstance(body, dict) else None
        if not isinstance(allowed, bool):
            raise ToolError("ASSIST-TOOLS-PROTOCOL")
        return allowed


class RefGate(Protocol):
    async def ref_allowed(self, person: str, ref: Ref) -> bool: ...


class GateRefCheck:
    """`RefCheck` of delivery: the link from the catalog, only after the gate allowed it."""

    def __init__(
        self,
        gate: RefGate,
        catalog: Callable[[], Catalog | None],
        *,
        timeout_s: float = REF_TIMEOUT_S,
    ) -> None:
        self.gate, self.catalog, self.timeout_s = gate, catalog, timeout_s

    async def link(self, person: str, ref: Ref) -> str | None:
        link = link_of(self.catalog(), ref) if is_resource(ref) else None
        if link is None:
            # Nothing to open: the gate is not asked.
            return None
        try:
            allowed = await asyncio.wait_for(self.gate.ref_allowed(person, ref), self.timeout_s)
        except TimeoutError:
            LOG.warning("reference check: the gate did not answer in time")
            return None
        except (ToolError, httpx.HTTPError, ValueError) as exc:
            LOG.info("reference check refused: %s", getattr(exc, "code", type(exc).__name__))
            return None
        return link if allowed is True else None
