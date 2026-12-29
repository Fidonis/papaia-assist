"""Internal calls to assist-gate for the registry grant (ADR 0027).

Only assist-core asks for a registry token, only assist-api hands in a
person's authorization code or asks whether a grant exists. Each caller signs
its requests with a secret of its own (Standard Webhooks scheme, as the inlet),
so one service cannot use the other's calls.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.auth.registry_grant import GrantMissingError, RegistryGrants
from app.auth.step_token import StepTokenError
from app.auth.transit import TransitError
from app.channels.codec import signed
from app.core.platform_tools import PAGES, RESOURCE_PART, RoomContext, ToolError
from app.core.room_checks import Question
from app.core.workflow_start import Draft, WorkflowError
from app.services.gate_delegation import DelegationCalls, delegation_routes
from app.services.gate_occasions import OccasionCalls, occasion_routes
from app.services.gate_refs import RefCalls, ref_routes
from app.services.gate_rooms import PeopleCalls, people_routes

if TYPE_CHECKING:
    from app.auth.delegations import GateDelegations
    from app.services.gate_flow import FlowLink, NoFlow
    from app.services.gate_occasions import OccasionLink
    from app.services.gate_rooms import PeopleLink
    from app.services.gate_tools import ToolLink

WINDOW_S = 300
# The id of a card of a writing call, as the gate makes it (ADR 0055).
CARD_ID = re.compile(r"[A-Za-z0-9_-]{32}")
# Resources in one question about their visibility at most (`check_access`, V-05).
CHECK_MAX = 100
# The fields of a reading call from the core; anything else is refused.
CALL_FIELDS = frozenset(
    {"person", "server", "tool", "pin", "args", "assistant", "room", "question"}
)
CALLER = "x-assist-caller"
# Which caller may use which call.
ALLOWED = {
    "/internal/registry/token": "assist-core",
    "/internal/registry/grant": "assist-api",
    "/internal/registry/status": "assist-api",
    "/internal/registry/revoke": "assist-api",
    # A person who left: every session of theirs ends, delegations included.
    "/internal/registry/leave": "assist-core",
    "/internal/registry/ask": "assist-core",
    "/internal/registry/collect": "assist-api",
    "/internal/flow/offers": "assist-core",
    "/internal/flow/start": "assist-core",
    "/internal/flow/list": "assist-api",
    "/internal/flow/release": "assist-api",
    "/internal/flow/mine": "assist-api",
    "/internal/tools/offers": "assist-core",
    "/internal/tools/call": "assist-core",
    "/internal/tools/prepare": "assist-core",
    "/internal/tools/confirm": "assist-core",
    "/internal/tools/check": "assist-core",
    "/internal/tools/draft": "assist-core",
    "/internal/tools/list": "assist-api",
    "/internal/tools/release": "assist-api",
    "/internal/tools/settle": "assist-api",
    "/internal/tools/mine": "assist-api",
    "/internal/tools/request": "assist-api",
    "/internal/tools/switch": "assist-api",
    "/internal/tools/forget": "assist-api",
    "/internal/delegation/grant": "assist-api",
    "/internal/delegation/list": "assist-api",
    "/internal/delegation/revoke": "assist-api",
    "/internal/occasion/search": "assist-api",
    "/internal/occasion/visible": "assist-api",
    "/internal/occasion/names": "assist-api",
    "/internal/people/lookup": "assist-api",
    # A linked source of a due reminder, checked at delivery (ASS-17).
    "/internal/refs/check": "assist-api",
}


def _valid(body: bytes, headers: Mapping[str, str], secret: str, now: float) -> str | None:
    """The webhook id of a correctly signed request within the window, else None."""
    wid, ts = headers.get("webhook-id"), headers.get("webhook-timestamp")
    sigs = headers.get("webhook-signature", "")
    try:
        key, stamp = base64.b64decode(secret.removeprefix("whsec_")), int(ts or "")
    except (binascii.Error, ValueError):
        return None
    if not wid or abs(now - stamp) > WINDOW_S:
        return None
    expected = hmac.new(key, f"{wid}.{stamp}.".encode() + body, hashlib.sha256).digest()
    for part in sigs.split():
        version, _, value = part.partition(",")
        try:
            given = base64.b64decode(value)
        except binascii.Error:
            continue
        if version == "v1" and hmac.compare_digest(given, expected):
            return wid
    return None


def add_gate_routes(
    app: FastAPI,
    grants: RegistryGrants,
    secrets: Mapping[str, str],
    *,
    clock: Callable[[], float] = time.time,
    flow: FlowLink | NoFlow | None = None,
    tools: ToolLink | None = None,
    delegations: GateDelegations | None = None,
    occasions: OccasionLink | None = None,
    people: PeopleLink | None = None,
) -> None:
    seen: dict[str, float] = {}
    if tools is not None and tools.signer is not None:
        signer = tools.signer

        async def jwks() -> Response:
            # Public keys only: servers of the suite check the context with them.
            return JSONResponse(signer.jwks(), headers={"Cache-Control": "max-age=300"})

        app.add_api_route("/context/jwks.json", jwks, methods=["GET"])

    def refused(code: str, status: int) -> Response:
        return JSONResponse({"code": code}, status)

    async def checked(request: Request) -> dict[str, Any] | Response:
        caller = request.headers.get(CALLER, "")
        secret = secrets.get(caller)
        body = await request.body()
        now = clock()
        wid = _valid(body, request.headers, secret, now) if secret else None
        if wid is None or ALLOWED.get(request.url.path) != caller:
            return refused("ASSIST-GATE-CALLER", 401)
        for old in [k for k, t in seen.items() if now - t > 2 * WINDOW_S]:
            del seen[old]
        if wid in seen:
            return refused("ASSIST-GATE-REPLAY", 401)
        seen[wid] = now
        try:
            data = json.loads(body)
        except ValueError:
            return refused("ASSIST-GATE-REQUEST", 400)
        if not isinstance(data, dict) or not isinstance(data.get("person"), str):
            return refused("ASSIST-GATE-REQUEST", 400)
        return data

    def route(path: str, handle: Callable[[dict[str, Any]], Awaitable[Response]]) -> None:
        async def endpoint(request: Request) -> Response:
            data = await checked(request)
            return data if isinstance(data, Response) else await handle(data)

        app.add_api_route(path, endpoint, methods=["POST"])

    async def token(data: dict[str, Any]) -> Response:
        try:
            raw = await grants.token(data["person"])
        except GrantMissingError as exc:
            return refused(exc.code, 404)
        except StepTokenError as exc:
            return refused(exc.code, 502)
        return JSONResponse({"token": raw})

    async def grant(data: dict[str, Any]) -> Response:
        fields = ("code", "code_verifier", "redirect_uri")
        if not all(isinstance(data.get(f), str) and data[f] for f in fields):
            return refused("ASSIST-GATE-REQUEST", 400)
        try:
            await grants.grant(
                data["person"], data["code"], data["code_verifier"], data["redirect_uri"]
            )
        except GrantMissingError as exc:
            return refused(exc.code, 403)
        return Response(status_code=204)

    async def status(data: dict[str, Any]) -> Response:
        return JSONResponse({"granted": await grants.granted(data["person"])})

    async def revoke(data: dict[str, Any]) -> Response:
        try:
            await grants.revoke(data["person"])
        except GrantMissingError as exc:  # in use for longer than anybody waits
            return refused(exc.code, 502)
        return Response(status_code=204)

    route("/internal/registry/leave", _leave(grants))
    route("/internal/registry/token", token)
    route("/internal/registry/grant", grant)
    route("/internal/registry/status", status)
    route("/internal/registry/revoke", revoke)

    groups = [
        _approval_routes(grants, refused),
        _flow_routes(flow, refused) if flow is not None else {},
        _tool_routes(tools, refused) if tools is not None else {},
        ref_routes(tools, refused) if tools is not None else {},
        delegation_routes(delegations, refused) if delegations is not None else {},
        occasion_routes(occasions, refused) if occasions is not None else {},
        people_routes(people, refused) if people is not None else {},
    ]
    for group in groups:
        for path, handle in group.items():
            route(path, handle)


def _leave(grants: RegistryGrants) -> Callable[[dict[str, Any]], Awaitable[Response]]:
    async def leave(data: dict[str, Any]) -> Response:
        try:
            await grants.leave(data["person"])
        except GrantMissingError as exc:
            return JSONResponse({"code": exc.code, "reason": exc.detail}, 502)
        except TransitError:  # no token opens now, so no session can be ended
            return JSONResponse({"code": "ASSIST-GRANT-IDP", "reason": "key_service"}, 502)
        return Response(status_code=204)

    return leave


def _approval_routes(
    grants: RegistryGrants, refused: Callable[[str, int], Response]
) -> dict[str, Callable[[dict[str, Any]], Awaitable[Response]]]:
    """Asking the person for a tap and fetching the answer (CIBA, ADR 0027)."""

    async def ask(data: dict[str, Any]) -> Response:
        hint = data.get("login_hint")
        if not isinstance(hint, str) or not hint:
            return refused("ASSIST-GATE-REQUEST", 400)
        try:
            code = await grants.ask(data["person"], hint)
        except GrantMissingError as exc:
            return refused(exc.code, 502)
        return JSONResponse({"code": code}, 202)

    async def collect(data: dict[str, Any]) -> Response:
        try:
            kept = await grants.collect(data["person"])
        except GrantMissingError as exc:
            return refused(exc.code, 502)
        return JSONResponse({"granted": kept})

    return {"/internal/registry/ask": ask, "/internal/registry/collect": collect}


def _flow_routes(
    flow: FlowLink | NoFlow, refused: Callable[[str, int], Response]
) -> dict[str, Callable[[dict[str, Any]], Awaitable[Response]]]:
    """Workflows of papaia Flow for the person (ADR 0029)."""

    def guarded(
        call: Callable[[dict[str, Any]], Awaitable[Response]],
    ) -> Callable[[dict[str, Any]], Awaitable[Response]]:
        async def handle(data: dict[str, Any]) -> Response:
            try:
                return await call(data)
            except GrantMissingError as exc:
                return refused(exc.code, 404)
            except WorkflowError as exc:
                return refused(exc.code, 409)

        return handle

    async def offers(data: dict[str, Any]) -> Response:
        return JSONResponse({"workflows": await flow.offers(data["person"])})

    async def listed(data: dict[str, Any]) -> Response:
        return JSONResponse({"workflows": await flow.listed(data["person"])})

    async def release(data: dict[str, Any]) -> Response:
        if not isinstance(data.get("workflow"), str) or not isinstance(data.get("on"), bool):
            return refused("ASSIST-GATE-REQUEST", 400)
        await flow.release(data["person"], data["workflow"], on=data["on"])
        return Response(status_code=204)

    async def start(data: dict[str, Any]) -> Response:
        try:
            draft = Draft.from_json(json.dumps(data.get("draft")))
        except (TypeError, ValueError):
            return refused("ASSIST-GATE-REQUEST", 400)
        return JSONResponse({"run": await flow.start(data["person"], draft)})

    async def mine(data: dict[str, Any]) -> Response:
        return JSONResponse({"workflows": await flow.mine(data["person"])})

    return {
        "/internal/flow/mine": guarded(mine),
        "/internal/flow/offers": guarded(offers),
        "/internal/flow/list": guarded(listed),
        "/internal/flow/release": guarded(release),
        "/internal/flow/start": guarded(start),
    }


_Handler = Callable[[dict[str, Any]], Awaitable[Response]]


def _tool_routes(
    tools: ToolLink, refused: Callable[[str, int], Response]
) -> dict[str, Callable[[dict[str, Any]], Awaitable[Response]]]:
    """Tool servers of the platform for the person (ADR 0032)."""

    def guarded(call: _Handler, *fields: tuple[str, type]) -> _Handler:
        async def handle(data: dict[str, Any]) -> Response:
            if not all(isinstance(data.get(f), kind) for f, kind in fields):
                return refused("ASSIST-GATE-REQUEST", 400)
            try:
                return await call(data)
            except GrantMissingError as exc:
                return refused(exc.code, 404)
            except ToolError as exc:
                return refused(exc.code, 409)

        return handle

    done = Response(status_code=204)
    where = (("server", str), ("tool", str))

    def assistant_of(d: dict[str, Any]) -> str:
        value = d.get("assistant", PAGES)
        if not isinstance(value, str) or not value:
            raise ToolError("ASSIST-GATE-REQUEST")
        return value

    async def offers(d: dict[str, Any]) -> Response:
        return JSONResponse({"tools": await tools.offers(d["person"], assistant_of(d))})

    async def call(d: dict[str, Any]) -> Response:
        if set(d) - CALL_FIELDS:
            return refused("ASSIST-GATE-REQUEST", 400)
        try:
            room = RoomContext.from_json(d["room"]) if "room" in d else RoomContext("direct")
            # The question's correlation id is kept only in the form of the rule (ASS-22-A13).
            question = Question.from_json(d["question"]) if "question" in d else None
        except ValueError:
            return refused("ASSIST-GATE-REQUEST", 400)
        return JSONResponse(
            await tools.call(
                d["person"],
                d["server"],
                d["tool"],
                d["pin"],
                d.get("args"),
                assistant=assistant_of(d),
                room=room,
                question=question,
            )
        )

    async def prepare(d: dict[str, Any]) -> Response:
        if set(d) - {"person", "server", "tool", "pin", "args", "assistant"}:
            return refused("ASSIST-GATE-REQUEST", 400)
        card = await tools.prepare(
            d["person"], d["server"], d["tool"], d["pin"], d.get("args"), assistant=assistant_of(d)
        )
        return JSONResponse(card)

    async def confirm(d: dict[str, Any]) -> Response:
        # The person is the one the core works for; the gate compares it with the card's.
        if set(d) != {"person", "card"} or not CARD_ID.fullmatch(d["card"]):
            return refused("ASSIST-GATE-REQUEST", 400)
        return JSONResponse(await tools.confirm(d["person"], d["card"]))

    async def check(d: dict[str, Any]) -> Response:
        asked = _resources(d["resources"])
        if asked is None or set(d) - {"person", "server", "resources", "assistant"}:
            return refused("ASSIST-GATE-REQUEST", 400)
        found = await tools.check(d["person"], d["server"], asked, assistant=assistant_of(d))
        return JSONResponse({"allowed": found})

    async def draft(d: dict[str, Any]) -> Response:
        text, name = d["description"], d.get("name", "")
        if not 10 <= len(text.strip()) <= 4000 or not isinstance(name, str) or len(name) > 120:  # noqa: PLR2004
            return refused("ASSIST-GATE-REQUEST", 400)
        out = await tools.draft(
            d["person"], d["server"], text.strip(), name.strip(), assistant=assistant_of(d)
        )
        return JSONResponse(out)

    async def listed(d: dict[str, Any]) -> Response:
        return JSONResponse({"servers": await tools.listed(d["person"])})

    async def release(d: dict[str, Any]) -> Response:
        await tools.release(
            d["person"], d["server"], d["tool"], scope=d["scope"], reads_only=d["reads_only"]
        )
        return done

    async def settle(d: dict[str, Any]) -> Response:
        await tools.settle(d["person"], d["server"], d["tool"], d["for"], grant=d["grant"])
        return done

    async def mine(d: dict[str, Any]) -> Response:
        return JSONResponse({"servers": await tools.mine(d["person"])})

    async def request(d: dict[str, Any]) -> Response:
        await tools.request(d["person"], d["name"], d["server"], d["tool"])
        return done

    async def switch(d: dict[str, Any]) -> Response:
        await tools.switch(d["person"], d["server"], on=d["on"])
        return done

    async def forget(d: dict[str, Any]) -> Response:
        try:
            await tools.forget(d["person"], d["for"])
        except GrantMissingError as exc:  # a session was not ended: to be asked again
            return refused(exc.code, 502)
        return done

    return {
        "/internal/tools/forget": guarded(forget, ("for", str)),
        "/internal/tools/offers": guarded(offers),
        "/internal/tools/call": guarded(call, *where, ("pin", str)),
        "/internal/tools/prepare": guarded(prepare, *where, ("pin", str), ("args", dict)),
        "/internal/tools/confirm": guarded(confirm, ("card", str)),
        "/internal/tools/check": guarded(check, ("server", str), ("resources", list)),
        "/internal/tools/draft": guarded(draft, ("server", str), ("description", str)),
        "/internal/tools/list": guarded(listed),
        "/internal/tools/release": guarded(release, *where, ("scope", str), ("reads_only", bool)),
        "/internal/tools/settle": guarded(settle, *where, ("for", str), ("grant", bool)),
        "/internal/tools/mine": guarded(mine),
        "/internal/tools/request": guarded(request, *where, ("name", str)),
        "/internal/tools/switch": guarded(switch, ("server", str), ("on", bool)),
    }


def _resources(raw: list[Any]) -> list[tuple[str, str]] | None:
    """1 to 100 pairs of kind and id of a resource, each a short printable id."""
    if not 1 <= len(raw) <= CHECK_MAX:
        return None
    out: list[tuple[str, str]] = []
    for pair in raw:
        if (
            not isinstance(pair, list)
            or len(pair) != 2  # noqa: PLR2004 - kind and id
            or not all(isinstance(v, str) and RESOURCE_PART.fullmatch(v) for v in pair)
        ):
            return None
        out.append((pair[0], pair[1]))
    return out


class GateClient(DelegationCalls, OccasionCalls, PeopleCalls, RefCalls):
    """assist-core and assist-api towards assist-gate."""

    def __init__(self, http: httpx.AsyncClient, *, caller: str, secret: str) -> None:
        self.http, self.caller, self.secret = http, caller, secret

    async def _call(self, path: str, data: dict[str, Any]) -> httpx.Response:
        body, headers = signed(data, self.secret, now=int(time.time()))
        try:
            return await self.http.post(
                path, content=body, headers={**headers, CALLER: self.caller}
            )
        except httpx.HTTPError:
            raise GrantMissingError("gate unreachable", "ASSIST-GATE-UNREACHABLE") from None

    async def registry_token(self, person: str) -> str:
        r = await self._call("/internal/registry/token", {"person": person})
        if r.status_code != httpx.codes.OK:
            code = r.json().get("code", "ASSIST-GRANT-MISSING") if r.content else ""
            raise GrantMissingError("no token from the gate", code or "ASSIST-GRANT-MISSING")
        return str(r.json()["token"])

    async def grant(self, person: str, code: str, verifier: str, redirect_uri: str) -> None:
        r = await self._call(
            "/internal/registry/grant",
            {
                "person": person,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
            },
        )
        if r.status_code != httpx.codes.NO_CONTENT:
            code_ = r.json().get("code", "ASSIST-GRANT-CODE") if r.content else "ASSIST-GRANT-CODE"
            raise GrantMissingError("the gate kept no grant", code_)

    async def leave(self, person: str) -> None:
        """End every session of a person who left; raises when one may still live."""
        r = await self._call("/internal/registry/leave", {"person": person})
        if r.status_code != httpx.codes.NO_CONTENT:
            why = ""
            with suppress(ValueError, AttributeError):  # an error page is no JSON object
                why = str(r.json().get("reason", ""))
            why = why or f"http_{r.status_code}"
            raise GrantMissingError("the sessions were not ended", "ASSIST-GRANT-IDP", detail=why)

    async def granted(self, person: str) -> bool:
        r = await self._call("/internal/registry/status", {"person": person})
        return r.status_code == httpx.codes.OK and bool(r.json().get("granted"))

    async def ask(self, person: str, login_hint: str) -> str:
        r = await self._call("/internal/registry/ask", {"person": person, "login_hint": login_hint})
        if r.status_code != httpx.codes.ACCEPTED:
            code = r.json().get("code", "ASSIST-GRANT-APPROVAL") if r.content else ""
            raise GrantMissingError("no approval requested", code or "ASSIST-GRANT-APPROVAL")
        return str(r.json()["code"])

    async def collect(self, person: str) -> bool:
        """After the person's tap: the gate fetches the approved session once."""
        r = await self._call("/internal/registry/collect", {"person": person})
        return r.status_code == httpx.codes.OK and bool(r.json().get("granted"))

    async def revoke(self, person: str) -> None:
        r = await self._call("/internal/registry/revoke", {"person": person})
        if r.status_code != httpx.codes.NO_CONTENT:
            raise GrantMissingError("the gate did not end the grant", "ASSIST-GATE-UNREACHABLE")

    async def _flow(self, path: str, data: dict[str, Any]) -> httpx.Response:
        try:
            r = await self._call(f"/internal/flow/{path}", data)
        except GrantMissingError as exc:
            raise WorkflowError(exc.code) from None
        if r.status_code >= httpx.codes.BAD_REQUEST:
            code = r.json().get("code", "") if r.content else ""
            if r.status_code == httpx.codes.NOT_FOUND and code.startswith("ASSIST-GRANT-"):
                raise GrantMissingError("no grant for Flow", code)
            raise WorkflowError(code or "ASSIST-WORKFLOW-REFUSED")
        return r

    async def flow_offers(self, person: str) -> list[dict[str, Any]]:
        return list((await self._flow("offers", {"person": person})).json()["workflows"])

    async def flow_mine(self, person: str) -> list[dict[str, Any]]:
        """Title and example phrases of what the person may start, for their own page."""
        return list((await self._flow("mine", {"person": person})).json()["workflows"])

    async def flow_list(self, person: str) -> list[dict[str, Any]]:
        return list((await self._flow("list", {"person": person})).json()["workflows"])

    async def flow_release(self, person: str, workflow: str, *, on: bool) -> None:
        await self._flow("release", {"person": person, "workflow": workflow, "on": on})

    async def flow_start(self, person: str, draft: Draft) -> str:
        body = {"person": person, "draft": json.loads(draft.to_json())}
        return str((await self._flow("start", body)).json()["run"])

    async def _tools(self, path: str, person: str, **data: Any) -> httpx.Response:
        try:
            r = await self._call(f"/internal/tools/{path}", {"person": person, **data})
        except GrantMissingError as exc:
            raise ToolError(exc.code) from None
        if r.status_code >= httpx.codes.BAD_REQUEST:
            code = r.json().get("code", "") if r.content else ""
            if r.status_code == httpx.codes.NOT_FOUND and code.startswith("ASSIST-GRANT-"):
                raise GrantMissingError("no grant for the tool server", code)
            raise ToolError(code or "ASSIST-TOOLS-REFUSED")
        return r

    async def tool_offers(self, person: str, assistant: str = PAGES) -> list[dict[str, Any]]:
        r = await self._tools("offers", person, assistant=assistant)
        return list(r.json()["tools"])

    async def tool_call(  # noqa: PLR0913 - the call and where it is made
        self,
        person: str,
        server: str,
        tool: str,
        pin: str,
        args: object,
        *,
        assistant: str = PAGES,
        room: RoomContext | None = None,
        question: Question | None = None,
    ) -> dict[str, Any]:
        where: dict[str, Any] = {"room": room.to_json()} if room is not None else {}
        if question is not None:
            where["question"] = question.to_json()
        r = await self._tools(
            "call",
            person,
            server=server,
            tool=tool,
            pin=pin,
            args=args,
            assistant=assistant,
            **where,
        )
        return dict(r.json())

    async def tool_prepare(  # noqa: PLR0913 - the call and where it is made
        self, person: str, server: str, tool: str, pin: str, args: object, *, assistant: str = PAGES
    ) -> dict[str, Any]:
        r = await self._tools(
            "prepare", person, server=server, tool=tool, pin=pin, args=args, assistant=assistant
        )
        return dict(r.json())

    async def tool_confirm(self, person: str, card: str) -> dict[str, Any]:
        return dict((await self._tools("confirm", person, card=card)).json())

    async def tool_check(
        self, person: str, server: str, resources: list[tuple[str, str]], *, assistant: str = PAGES
    ) -> list[bool]:
        r = await self._tools(
            "check",
            person,
            server=server,
            resources=[list(p) for p in resources],
            assistant=assistant,
        )
        found = r.json().get("allowed")
        if not isinstance(found, list) or not all(isinstance(a, bool) for a in found):
            raise ToolError("ASSIST-TOOLS-PROTOCOL")
        if len(found) != len(resources):
            raise ToolError("ASSIST-TOOLS-PROTOCOL")
        return found

    async def tool_draft(
        self, person: str, server: str, description: str, name: str, *, assistant: str
    ) -> dict[str, Any]:
        r = await self._tools(
            "draft",
            person,
            server=server,
            description=description,
            name=name,
            assistant=assistant,
        )
        return dict(r.json())

    async def tool_list(self, person: str) -> list[dict[str, Any]]:
        return list((await self._tools("list", person)).json()["servers"])

    async def tool_release(
        self, person: str, server: str, tool: str, *, scope: str, reads_only: bool
    ) -> None:
        await self._tools(
            "release", person, server=server, tool=tool, scope=scope, reads_only=reads_only
        )

    async def tool_settle(
        self, person: str, server: str, tool: str, for_person: str, *, grant: bool
    ) -> None:
        body = {"server": server, "tool": tool, "for": for_person, "grant": grant}
        await self._tools("settle", person, **body)

    async def tool_mine(self, person: str) -> list[dict[str, Any]]:
        return list((await self._tools("mine", person)).json()["servers"])

    async def tool_request(self, person: str, name: str, server: str, tool: str) -> None:
        await self._tools("request", person, name=name, server=server, tool=tool)

    async def tool_switch(self, person: str, server: str, *, on: bool) -> None:
        await self._tools("switch", person, server=server, on=on)

    async def tool_forget(self, admin: str, person: str) -> None:
        await self._tools("forget", admin, **{"for": person})


class PersonFirstToken:
    """The person's own token for the registry; without a grant, the service's.

    `fallback` is None where the service must never act without the person
    (profile kritis): then a missing grant stops the call, and with the
    person's user name (`login_hint`) the gate asks the person for a tap; the
    next call after the approval works.
    """

    def __init__(
        self,
        gate: GateClient,
        person: str,
        fallback: Callable[[], Awaitable[str]] | None,
        *,
        login_hint: str = "",
    ) -> None:
        self.gate, self.person, self.fallback = gate, person, fallback
        self.login_hint = login_hint

    async def __call__(self) -> str:
        try:
            return await self.gate.registry_token(self.person)
        except GrantMissingError as exc:
            if self.fallback is not None:
                return await self.fallback()
            if not self.login_hint or exc.code != "ASSIST-GRANT-MISSING":
                raise
            code = await self.gate.ask(self.person, self.login_hint)
            raise GrantMissingError(
                "the person was asked to confirm",
                "ASSIST-GRANT-APPROVAL-PENDING",
                detail=f"Assist-{code}",
            ) from None
