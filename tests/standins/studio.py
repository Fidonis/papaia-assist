"""Stand-in of the assistant channel of the platform's app builder (`/gw/v1/assistant/...`).

Written against the published contract (the builder's ADR on apps as
assistant capabilities and its guide for connecting Assist), not against its
code: the person's token for exactly one audience plus `X-Papaia-Assist-Context`
on every request, checked as the contract states (ES256 by `kid`, `typ`,
`iss`, `aud`, lifetime at most 60 s, `jti` once, `ty_tok`, `sub`, `act.sub`,
`ty_room`, `ty_participants`). Answers: a list of tools with `_meta`, a direct
answer, the one shape of a group answer, refusals with their codes, and
prepared drafts.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

import httpx
import jwt

AUDIENCE = "papaia-studio-assist"
ISSUER = "assist-test"
URL = "https://studio.test/gw/v1/assistant/mcp"
DRAFTS = "https://studio.test/gw/v1/assistant/drafts"
_ACT = re.compile(r"^assist:[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_PID = re.compile(r"[!#-~]{1,255}")

STOCK: dict[str, Any] = {
    "name": "lager-bestand",
    "title": "Lager: Bestand",
    "description": "Bestand eines Artikels. Examples: Wie viel Toner ist da? (app Lager)",
    "inputSchema": {
        "type": "object",
        "properties": {"artikel": {"type": "string", "maxLength": 40, "title": "Artikel"}},
        "required": ["artikel"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
    "_meta": {
        "papaia/data_class": "internal",
        "papaia/contract_digest": "sha256:" + "a" * 64,
        "papaia/app": "lager",
    },
}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class StandInStudio:
    def __init__(self, jwks: Callable[[], dict[str, Any]]) -> None:
        self.jwks = jwks
        self.tools = [dict(STOCK)]
        self.seen_jti: set[str] = set()
        self.contexts: list[dict[str, Any]] = []
        # The members of the room as the directory says: person id -> may open the app.
        self.may_open: dict[str, bool] = {}
        self.refuse_tool = ""  # an `error` of a refused tool call
        self.draft_status = 201
        self.draft_body: dict[str, Any] = {}

    def _problem(self, status: int, code: str) -> httpx.Response:
        body = {"type": "about:blank", "status": status, "code": code}
        return httpx.Response(
            status, json=body, headers={"content-type": "application/problem+json"}
        )

    def _check(self, request: httpx.Request) -> dict[str, Any] | httpx.Response:  # noqa: PLR0911
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        token = jwt.decode(bearer, options={"verify_signature": False})
        if token.get("aud") != AUDIENCE:
            return self._problem(401, "token_audience")
        raw = request.headers.get("x-papaia-assist-context")
        if not raw:
            return self._problem(401, "context_missing")
        header = jwt.get_unverified_header(raw)
        if header.get("typ") != "papaia-assist-context+jwt" or header.get("alg") != "ES256":
            return self._problem(401, "context_invalid")
        keys = {k["kid"]: k for k in self.jwks()["keys"]}
        jwk = keys.get(header.get("kid"))
        if jwk is None:
            return self._problem(401, "context_signature")
        try:
            claims = jwt.decode(
                raw, jwt.PyJWK(jwk).key, algorithms=["ES256"], audience=AUDIENCE, issuer=ISSUER
            )
        except jwt.PyJWTError:
            return self._problem(401, "context_signature")
        if claims["exp"] - claims["iat"] > 60:  # noqa: PLR2004
            return self._problem(401, "context_lifetime")
        if claims.get("ty_tok") != _b64(hashlib.sha256(bearer.encode()).digest()):
            return self._problem(401, "context_binding")
        if claims.get("sub") != token.get("sub"):
            return self._problem(401, "context_subject")
        if not _ACT.fullmatch(str((claims.get("act") or {}).get("sub"))):
            return self._problem(401, "context_actor")
        if claims["jti"] in self.seen_jti:
            return self._problem(401, "context_replay")
        self.seen_jti.add(claims["jti"])
        room = claims.get("ty_room", "group")
        listed = claims.get("ty_participants")
        if listed is not None:
            ids = listed.get("person_ids")
            if room != "group":
                return self._problem(401, "context_invalid")
            if ids is not None and (
                listed["count"] > 100  # noqa: PLR2004
                or len(ids) != listed["count"]
                or len(set(ids)) != len(ids)
                or token.get("person_id") not in ids
                or not all(_PID.fullmatch(i) for i in ids)
            ):
                return self._problem(403, "context_participants")
            if ids is None and listed["count"] <= 100:  # noqa: PLR2004
                return self._problem(403, "context_participants")
        self.contexts.append(claims)
        return claims

    def _reply(self, rid: Any, result: dict[str, Any]) -> httpx.Response:
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "result": result})

    def _answer(self, claims: dict[str, Any]) -> dict[str, Any]:
        rows = [{"artikel": "Toner", "bestand": 4}]
        if claims.get("ty_room", "group") == "direct":
            payload = {"columns": ["artikel", "bestand"], "rows": rows, "data_class": "internal"}
            return {
                "content": [{"type": "text", "text": json.dumps(payload)}],
                "structuredContent": payload,
                "isError": False,
                "_meta": {"papaia/data_class": "internal"},
            }
        listed = (claims.get("ty_participants") or {}).get("person_ids")
        everyone = listed is not None and all(self.may_open.get(p, False) for p in listed)
        if listed is None:
            # A room it cannot evaluate gets public content only: this answer is internal.
            return {
                "content": [{"type": "text", "text": '{"error": "room_class"}'}],
                "structuredContent": {"error": "room_class"},
                "isError": True,
                "_meta": {"papaia/data_class": "public"},
            }
        payload = {
            "room": "group",
            "abstracted": not everyone,
            "columns": ["artikel", "bestand"] if everyone else [],
            "rows": rows if everyone else [],
            "count": 1,
            "truncated": False,
            "link": "https://studio.test/a/lager",
            "data_class": "internal" if everyone else "public",
        }
        return {
            "content": [{"type": "text", "text": json.dumps(payload)}],
            "structuredContent": payload,
            "isError": False,
            "_meta": {"papaia/data_class": payload["data_class"]},
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        checked = self._check(request)
        if isinstance(checked, httpx.Response):
            return checked
        if str(request.url) == DRAFTS:
            if self.draft_status != 201:  # noqa: PLR2004
                return self._problem(self.draft_status, "qualification_required")
            body = json.loads(request.content)
            return httpx.Response(
                201,
                json={
                    "status": "prepared",
                    "link": "https://studio.test/my-apps/new#assistant-draft=sealed",
                    "name": body.get("name") or "Urlaubsliste",
                    "tier": "T",
                    "approver": "Team",
                    "reasons": ["private"],
                    "expires_at": "2026-11-21T10:00:00+00:00",
                    **self.draft_body,
                },
            )
        msg = json.loads(request.content)
        method, rid = msg.get("method"), msg.get("id")
        if rid is None:
            return httpx.Response(202)
        if method == "initialize":
            return self._reply(
                rid,
                {
                    "protocolVersion": msg["params"]["protocolVersion"],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "stand-in", "version": "1"},
                },
            )
        if method == "tools/list":
            return self._reply(rid, {"tools": self.tools})
        if method == "tools/call":
            if self.refuse_tool:
                err = {"error": self.refuse_tool}
                return self._reply(
                    rid,
                    {
                        "content": [{"type": "text", "text": json.dumps(err)}],
                        "structuredContent": err,
                        "isError": True,
                    },
                )
            return self._reply(rid, self._answer(checked))
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "error": {"code": -32601}})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
