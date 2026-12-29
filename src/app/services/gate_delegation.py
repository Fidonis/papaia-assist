"""Internal calls of assist-api to assist-gate for delegations (sicherheit 1.10, F-ASS-07).

assist-api hands in the code of the person's fresh sign-in and the chosen
purposes; the gate redeems the code itself, so the token in plain text never
leaves the gate. Every field is checked here, unknown fields are refused.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import httpx
from fastapi.responses import JSONResponse, Response

from app.auth.delegations import PURPOSES, DelegationError, GateDelegations
from app.auth.registry_grant import GrantMissingError

Handler = Callable[[dict[str, Any]], Awaitable[Response]]
MAX_FIELD = 4096
_GRANT = {"person", "code", "code_verifier", "redirect_uri", "purposes", "max_days"}
_REVOKE = {"person", "id", "purpose"}


def _text(data: dict[str, Any], name: str) -> bool:
    value = data.get(name)
    return isinstance(value, str) and 0 < len(value) <= MAX_FIELD


def delegation_routes(
    delegations: GateDelegations, refused: Callable[[str, int], Response]
) -> dict[str, Handler]:
    async def grant(d: dict[str, Any]) -> Response:
        purposes = d.get("purposes")
        if (
            set(d) != _GRANT
            or not all(_text(d, f) for f in ("code", "code_verifier", "redirect_uri"))
            or not isinstance(purposes, list)
            or not all(isinstance(p, str) for p in purposes)
            or len(set(purposes)) != len(purposes)
            or type(d["max_days"]) is not int
        ):
            return refused("ASSIST-GATE-REQUEST", 400)
        try:
            row = await delegations.grant(
                d["person"],
                d["code"],
                d["code_verifier"],
                d["redirect_uri"],
                purposes=frozenset(purposes),
                max_days=d["max_days"],
            )
        except DelegationError as exc:
            return refused(exc.code, 403)
        except GrantMissingError as exc:
            return refused(exc.code, 403 if exc.code != "ASSIST-GRANT-IDP" else 502)
        return JSONResponse(row.public(), 201)

    async def listed(d: dict[str, Any]) -> Response:
        if set(d) != {"person"}:
            return refused("ASSIST-GATE-REQUEST", 400)
        return JSONResponse([r.public() for r in await delegations.list(d["person"])])

    async def revoke(d: dict[str, Any]) -> Response:
        if set(d) != _REVOKE or not _text(d, "id") or d["purpose"] not in PURPOSES:
            return refused("ASSIST-GATE-REQUEST", 400)
        try:
            found = await delegations.revoke(d["person"], d["id"], d["purpose"])
        except GrantMissingError as exc:  # in use for longer than anybody waits
            return refused(exc.code, 502)
        if not found:
            return refused("ASSIST-DELEGATION-UNKNOWN", 404)
        return Response(status_code=204)

    return {
        "/internal/delegation/grant": grant,
        "/internal/delegation/list": listed,
        "/internal/delegation/revoke": revoke,
    }


class _Signed(Protocol):
    async def _call(self, path: str, data: dict[str, Any]) -> httpx.Response: ...


class DelegationCalls:
    """assist-api's side of the calls, mixed into the gate client (its signed `_call`)."""

    async def delegation_grant(
        self: _Signed,
        person: str,
        code: str,
        verifier: str,
        redirect_uri: str,
        *,
        purposes: list[str],
        max_days: int,
    ) -> dict[str, Any]:
        r = await self._call(
            "/internal/delegation/grant",
            {
                "person": person,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
                "purposes": purposes,
                "max_days": max_days,
            },
        )
        if r.status_code != httpx.codes.CREATED:
            code_ = r.json().get("code", "") if r.content else ""
            raise GrantMissingError(
                "the gate kept no delegation", code_ or "ASSIST-GATE-UNREACHABLE"
            )
        return dict(r.json())

    async def delegation_list(self: _Signed, person: str) -> list[dict[str, Any]]:
        r = await self._call("/internal/delegation/list", {"person": person})
        if r.status_code != httpx.codes.OK:
            raise GrantMissingError("no list from the gate", "ASSIST-GATE-UNREACHABLE")
        return list(r.json())

    async def delegation_revoke(
        self: _Signed, person: str, delegation_id: str, purpose: str
    ) -> bool:
        r = await self._call(
            "/internal/delegation/revoke",
            {"person": person, "id": delegation_id, "purpose": purpose},
        )
        if r.status_code == httpx.codes.NOT_FOUND:
            return False
        if r.status_code != httpx.codes.NO_CONTENT:
            raise GrantMissingError("the gate did not revoke", "ASSIST-GATE-UNREACHABLE")
        return True
