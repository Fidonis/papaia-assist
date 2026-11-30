"""Stand-in of a tool server of the platform (MCP over streamable HTTP).

Only what the gate uses: `initialize`, `notifications/initialized`,
`tools/list` and `tools/call` as JSON-RPC over POST, answered as JSON or as an
event stream, with the person's token for the audience of this server.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import jwt

SEARCH: dict[str, Any] = {
    "name": "search_pages",
    "title": "Search pages",
    "description": "Search the pages of the wiki.",
    "inputSchema": {
        "type": "object",
        "required": ["query"],
        "properties": {"query": {"type": "string", "maxLength": 200}},
    },
    "annotations": {"readOnlyHint": True},
}
EDIT: dict[str, Any] = {
    "name": "edit_page",
    "description": "Change a page of the wiki.",
    "inputSchema": {
        "type": "object",
        "required": ["page", "text"],
        "properties": {"page": {"type": "string"}, "text": {"type": "string"}},
    },
}


def envelope(error_class: str) -> dict[str, Any]:
    """The kit's error envelope (`error.v1`) as a server of the platform sends it."""
    return {
        "type": f"https://schemas.papaia.dev/errors/{error_class}",
        "title": "Refused",
        "status": 403 if error_class == "forbidden_or_not_found" else 400,
        "code": "MCP-DOCS-001",
        "class": error_class,
        "message": "Refused.",
        "hint": "None.",
        "correlation_id": "c-1",
        "retryable": False,
    }


class StandInToolServer:
    def __init__(self, audience: str, *tools: dict[str, Any], sse: bool = False) -> None:
        self.audience, self.tools, self.sse = audience, [dict(t) for t in tools], sse
        self.calls: list[tuple[str, str, Any]] = []  # (subject, tool, arguments)
        # Per call: `_meta` of the request, its correlation header and idempotency key.
        self.traces: list[tuple[dict[str, Any], str, str]] = []
        self.lists = 0
        self.down = False
        self.status = 200
        self.redirect = ""
        # What a call answers: text per (subject, tool, arguments).
        self.answer: Callable[[str, str, dict[str, Any]], str] = lambda sub, tool, args: (
            f"{tool} for {sub}: nothing found"
        )
        # Structured content a call answers besides the text, per (subject,
        # tool, arguments); None answers text only (`check_access` answers here).
        self.structured: Callable[[str, str, dict[str, Any]], dict[str, Any] | None] = (
            lambda sub, tool, args: None
        )
        self.fails = False  # the tool reports an error of its own
        self.more = ""  # the list announces a further page
        # The class of the kit's error envelope a call is refused with, per
        # (subject, tool, arguments); None answers the call.
        self.refusal: Callable[[str, str, dict[str, Any]], str | None] = lambda sub, tool, args: (
            None
        )

    def _reply(self, rid: Any, result: dict[str, Any]) -> httpx.Response:
        body = {"jsonrpc": "2.0", "id": rid, "result": result}
        headers = {"mcp-session-id": "s-1"}
        if self.sse:
            text = f"event: message\ndata: {json.dumps(body)}\n\n"
            return httpx.Response(
                200, content=text, headers={**headers, "content-type": "text/event-stream"}
            )
        return httpx.Response(200, json=body, headers=headers)

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        if self.redirect:
            return httpx.Response(307, headers={"location": self.redirect})
        if self.status != httpx.codes.OK:
            return httpx.Response(self.status)
        raw = request.headers.get("authorization", "").removeprefix("Bearer ")
        try:
            claims = jwt.decode(raw, options={"verify_signature": False})
        except jwt.PyJWTError:
            return httpx.Response(401)
        aud = claims.get("aud")
        if self.audience not in (aud if isinstance(aud, list) else [aud]):
            return httpx.Response(401)
        sub = str(claims["sub"])
        msg = json.loads(request.content)
        method, rid = msg.get("method"), msg.get("id")
        if method == "initialize":
            return self._reply(
                rid,
                {
                    "protocolVersion": msg["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "stand-in", "version": "1"},
                },
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/list":
            self.lists += 1
            # Any further key stands for the protocol's mark of a next page.
            mark = {"more": self.more} if self.more else {}
            return self._reply(rid, {"tools": self.tools, **mark})
        if method == "tools/call":
            name, args = msg["params"]["name"], msg["params"].get("arguments", {})
            self.calls.append((sub, name, args))
            self.traces.append(
                (
                    dict(msg["params"].get("_meta") or {}),
                    request.headers.get("x-papaia-correlation-id", ""),
                    request.headers.get("idempotency-key", ""),
                )
            )
            refused = self.refusal(sub, name, args)
            if refused is not None:
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": rid,
                        "error": {"code": -32003, "message": "refused", "data": envelope(refused)},
                    },
                )
            text = self.answer(sub, name, args)
            result: dict[str, Any] = {
                "content": [{"type": "text", "text": text}],
                "isError": self.fails,
            }
            shaped = self.structured(sub, name, args)
            if shaped is not None:
                result["structuredContent"] = shaped
            return self._reply(rid, result)
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "no"}},
        )

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
