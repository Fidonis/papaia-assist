"""assist-gate's part of group rooms (F-ASS-17, F-ASS-19; sicherheit 1.4, 2.4; ADR 0054).

People lookup: assist-api asks for a person by whole name or mail address; the
gate asks the core's people service `GET /v1/people/lookup` with the person's
own token for the one audience `papaia-people` (RE-51, MN-16). Partial
queries never leave the gate.

Rights check per member (procedure 2): the asker's tool call is made with her
own token as always. In a group room, a read whose catalog operation declares
`server_and_check_access` keeps only the hits every further member may see:
for each member the gate redeems that member's own delegation
`assist.room-check`, exchanges it for the server's audience and asks
`check_access` once (contract V-05). No read with another person's token,
no service account, nothing kept after the question. An operation without a
declared procedure is not called in a group room (ASS-22-A8). Every check
carries the question's correlation id and `purpose: rights_check`
(ASS-22-A13); the checks of one read are taken from the room's limit per
minute before the first, all or none (ASS-22-A11).
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from fastapi.responses import JSONResponse, Response

from app.auth.registry_grant import GrantMissingError
from app.auth.step_token import StepTokenError
from app.core.platform_tools import RoomContext, ToolError
from app.core.room_checks import PURPOSE
from app.core.room_rights import Budget, Hit, Resource, intersect

PEOPLE_AUDIENCE = "papaia-people"
PEOPLE_ROLE = "assist-member"
PEOPLE_MAX = 5
ROOM_CHECK = "assist.room-check"
PROCEDURE = "server_and_check_access"
RESULT_CHARS = 8000
# A whole name of two to five words, or a whole mail address (RE-51); the
# people service checks again, this only keeps partial queries at home.
_WORD = r"[^\W\d_][^\W\d_'.-]*(?:['.-][^\W\d_]+)*"
WHOLE_NAME = re.compile(rf"{_WORD}(?: {_WORD}){{1,4}}")
MAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
SUB = re.compile(r"[A-Za-z0-9._@:-]{1,128}")
_ID = re.compile(r"[!-~]{1,200}")


class Holder(Protocol):
    async def subject(self, person: str, purpose: str) -> str | None: ...


class Stepper(Protocol):
    async def step(
        self, subject: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, float]: ...


class Caller(Protocol):
    async def call_tool(  # noqa: PLR0913 - the call and how it is traced
        self,
        token: str,
        name: str,
        args: dict[str, Any],
        extra: Any = None,
        *,
        correlation_id: str = "",
        purpose: str = "",
    ) -> dict[str, Any]: ...


class DelegatedCheck:
    """`check_access` for one member of a room with that member's own delegation.

    The call names the question it belongs to and its purpose, so the tool
    server's event tells it apart from the member's own actions (ASS-22-A13).
    """

    def __init__(  # noqa: PLR0913 - the check and the question it is for
        self,
        delegations: Holder,
        exchange: Stepper,
        client: Caller,
        *,
        audience: str,
        scope: str,
        correlation_id: str,
    ) -> None:
        self.delegations, self.exchange, self.client = delegations, exchange, client
        self.audience, self.scope, self.correlation_id = audience, scope, correlation_id

    async def __call__(
        self, member: str, resources: tuple[Resource, ...]
    ) -> frozenset[Resource] | None:
        try:
            subject = await self.delegations.subject(member, ROOM_CHECK)
            if subject is None:
                return None  # no consent: the member is not checked at all
            token, _ = await self.exchange.step(subject, member, self.audience, self.scope)
            result = await self.client.call_tool(
                token,
                "check_access",
                {"resources": [{"type": t, "id": i} for t, i in resources], "right": "read"},
                correlation_id=self.correlation_id,
                purpose=PURPOSE,
            )
        except (GrantMissingError, StepTokenError, ToolError):
            return None
        return _allowed(result, resources)


def _allowed(result: Mapping[str, Any], asked: tuple[Resource, ...]) -> frozenset[Resource] | None:
    """The resources the answer allows; None for anything but the contract's form."""
    shaped = result.get("structuredContent")
    rows = shaped.get("results") if isinstance(shaped, Mapping) else None
    if result.get("isError") is True or not isinstance(rows, list):
        return None
    out: set[Resource] = set()
    for row in rows:
        if not isinstance(row, Mapping) or not isinstance(row.get("allowed"), bool):
            return None
        if row["allowed"]:
            out.add((str(row.get("type")), str(row.get("id"))))
    return frozenset(out) & frozenset(asked)


@dataclass(frozen=True)
class RoomResult:
    text: str
    room_safe: bool
    withheld: bool
    procedure: str
    # `check_access` calls of this read, one per member checked (ASS-22-A13 row).
    checked: int = 0
    # The room's limit per minute applied: public items only (ASS-22-A11).
    limited: bool = False


def _hits(result: Mapping[str, Any]) -> list[tuple[Hit, Mapping[str, Any]]]:
    """The hits of a result as `structuredContent.items[]` with `type` and `id`."""
    shaped = result.get("structuredContent")
    items = shaped.get("items") if isinstance(shaped, Mapping) else None
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping):
            continue
        t, i = item.get("type"), item.get("id")
        if isinstance(t, str) and isinstance(i, str) and _ID.fullmatch(t) and _ID.fullmatch(i):
            out.append((Hit(t, i, public=item.get("public") is True), item))
    return out


async def room_result(
    result: Mapping[str, Any] | None,
    room: RoomContext,
    op: Any,
    check: Callable[[str, tuple[Resource, ...]], Awaitable[frozenset[Resource] | None]] | None,
    *,
    budget: Budget | None = None,
) -> RoomResult | None:
    """A group room's share of a result; None outside a group room.

    Called with `result=None` before the call: refuses an operation without a
    declared procedure, so the server is not asked at all.
    """
    if room.kind != "group" or op is None:
        return None
    declared = getattr(op, "rights_check", "") == PROCEDURE
    if not declared:
        raise ToolError("ASSIST-TOOLS-ROOM")
    if result is None:
        return None
    found = _hits(result)
    cut = await intersect(
        (h for h, _ in found), room.others, check, declared, count=room.count, budget=budget
    )
    kept = {h.resource for h in cut.kept}
    items = [dict(item) for h, item in found if h.resource in kept]
    # Only the kept items go on; never the server's own text, which may name the rest.
    text = json.dumps({"items": items}, ensure_ascii=False)[:RESULT_CHARS]
    return RoomResult(
        text,
        room_safe=True,
        withheld=cut.withheld,
        procedure=cut.procedure,
        checked=cut.checked,
        limited=cut.limited,
    )


# -- people lookup --------------------------------------------------------------


class Tokens(Protocol):
    async def token(self, person: str, audience: str = "") -> str: ...


class PeopleLink:
    """The core's people lookup with the person's own token (RE-51)."""

    def __init__(self, http: httpx.AsyncClient, grants: Tokens) -> None:
        self.http, self.grants = http, grants

    async def lookup(self, person: str, query: str) -> list[dict[str, str]]:
        q = query.strip()
        if len(q) > 254 or not (WHOLE_NAME.fullmatch(q) or MAIL.fullmatch(q)):  # noqa: PLR2004
            raise ToolError("ASSIST-ROOM-QUERY")
        try:
            token = await self.grants.token(person, PEOPLE_AUDIENCE)
            r = await self.http.get(
                "/v1/people/lookup",
                params={"q": q, "role": PEOPLE_ROLE},
                headers={"Authorization": f"Bearer {token}"},
            )
        except (GrantMissingError, StepTokenError):
            raise ToolError("ASSIST-ROOM-LOOKUP") from None
        except httpx.HTTPError:
            raise ToolError("ASSIST-ROOM-LOOKUP") from None
        if r.status_code == httpx.codes.TOO_MANY_REQUESTS:
            raise ToolError("ASSIST-ROOM-BUSY")
        if r.status_code != httpx.codes.OK:
            raise ToolError("ASSIST-ROOM-LOOKUP")
        try:
            rows = r.json().get("people")
        except (ValueError, AttributeError):
            raise ToolError("ASSIST-ROOM-LOOKUP") from None
        if not isinstance(rows, list) or len(rows) > PEOPLE_MAX:
            raise ToolError("ASSIST-ROOM-LOOKUP")
        out = []
        for row in rows:
            sub = row.get("sub") if isinstance(row, Mapping) else None
            name = row.get("display_name") if isinstance(row, Mapping) else None
            if not isinstance(sub, str) or not SUB.fullmatch(sub) or ".." in sub:
                raise ToolError("ASSIST-ROOM-LOOKUP")
            if not isinstance(name, str) or not 0 < len(name) <= 200:  # noqa: PLR2004
                raise ToolError("ASSIST-ROOM-LOOKUP")
            out.append({"sub": sub, "display_name": name})
        return out


Handler = Callable[[dict[str, Any]], Awaitable[Response]]


def people_routes(
    people: PeopleLink, refused: Callable[[str, int], Response]
) -> dict[str, Handler]:
    async def lookup(d: dict[str, Any]) -> Response:
        if set(d) != {"person", "q"} or not isinstance(d["q"], str):
            return refused("ASSIST-GATE-REQUEST", 400)
        try:
            found = await people.lookup(d["person"], d["q"])
        except ToolError as exc:
            return refused(exc.code, 429 if exc.code == "ASSIST-ROOM-BUSY" else 422)
        return JSONResponse({"people": found})

    return {"/internal/people/lookup": lookup}


# The codes of the gate's lookup a page shows as they are; any other becomes LOOKUP.
ROOM_CODES = frozenset({"ASSIST-ROOM-QUERY", "ASSIST-ROOM-BUSY", "ASSIST-ROOM-LOOKUP"})


class _Signed(Protocol):
    async def _call(self, path: str, data: dict[str, Any]) -> httpx.Response: ...


class PeopleCalls:
    """assist-api's side, mixed into the gate client (its signed `_call`).

    The only way it fails is a `ToolError` with a code the page can show: an
    unreachable gate or an answer that is not the gate's becomes
    `ASSIST-ROOM-LOOKUP`.
    """

    async def people_lookup(self: _Signed, person: str, query: str) -> list[dict[str, str]]:
        try:
            r = await self._call("/internal/people/lookup", {"person": person, "q": query})
            body = r.json() if r.content else {}
        except (GrantMissingError, ValueError):
            raise ToolError("ASSIST-ROOM-LOOKUP") from None
        if not isinstance(body, dict):
            raise ToolError("ASSIST-ROOM-LOOKUP")
        if r.status_code != httpx.codes.OK:
            code = body.get("code")
            raise ToolError(code if code in ROOM_CODES else "ASSIST-ROOM-LOOKUP")
        people = body.get("people")
        if not isinstance(people, list) or not all(
            isinstance(p, dict)
            and isinstance(p.get("sub"), str)
            and isinstance(p.get("display_name"), str)
            for p in people
        ):
            raise ToolError("ASSIST-ROOM-LOOKUP")
        return [{"sub": p["sub"], "display_name": p["display_name"]} for p in people]
