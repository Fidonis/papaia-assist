"""Client for a tool server of the platform: MCP over streamable HTTP (ADR 0032).

Only listing and calling tools. Every operation opens its own session with
the token it was given, so no session outlives the token of a person. The
server's answer is read up to a limit; a redirect, another content type or an
error of the tool is an error here, never a result.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

import httpx
from papaia_kit.correlation import correlation_headers, mcp_meta

from app.core.platform_tools import ToolError

PROTOCOL = "2025-06-18"
MAX_BYTES = 256_000
# What `_meta.purpose` may say of a call (ASS-22-A13).
PURPOSES = frozenset({"rights_check"})
# Headers made anew for every request (the signed context, ADR 0036).
Extra = Callable[[], Mapping[str, str]] | None
# Refusals of a server of the suite that concern the room or the pace, not the tool.
ROOM_CODES = frozenset({"room_class", "context_participants", "unavailable"})
BUSY_CODES = frozenset({"rate_limited"})


# Classes of the kit's error envelope (`error.v1`) a server of the platform
# refuses with, as codes of the catalogue: the target system decides, the
# person reads why (ASS-29-A1). No text of the server is passed on.
CLASS_CODES = {
    "forbidden_or_not_found": "ASSIST-TOOLS-DENIED",
    "unauthenticated": "ASSIST-TOOLS-REFUSED",
    "identity_revoked": "ASSIST-TOOLS-REFUSED",
    "invalid_input": "ASSIST-TOOL-ARGUMENTS",
    "conflict": "ASSIST-TOOLS-FAILED",
    "rate_limited": "ASSIST-TOOLS-BUSY",
    "budget_exceeded": "ASSIST-TOOLS-BUSY",
    "upstream_unavailable": "ASSIST-TOOLS-UNREACHABLE",
    "class_exceeded": "ASSIST-TOOLS-CLASS",
    "contract_mismatch": "ASSIST-TOOLS-CHANGED",
    "internal_error": "ASSIST-TOOLS-FAILED",
}


def _refusal(code: object) -> str:
    if code in ROOM_CODES:
        return "ASSIST-TOOLS-ROOM"
    if code in BUSY_CODES:
        return "ASSIST-TOOLS-BUSY"
    return ""


def _of_class(found: object) -> str:
    """The code for the class of an error envelope, if `found` is one."""
    error_class = found.get("class") if isinstance(found, dict) else None
    return CLASS_CODES.get(error_class, "") if isinstance(error_class, str) else ""


class ToolServerError(ToolError):
    """The server did not answer as a tool server should."""


class McpClient:
    def __init__(self, http: httpx.AsyncClient, url: str, *, max_bytes: int = MAX_BYTES) -> None:
        self.http, self.url, self.max_bytes = http, url, max_bytes

    async def _post(
        self, token: str, message: dict[str, Any], session: dict[str, str], extra: Extra = None
    ) -> dict[str, Any] | None:
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **session,
            **(extra() if extra is not None else {}),
        }
        try:
            async with self.http.stream(
                "POST", self.url, json=message, headers=headers, follow_redirects=False
            ) as r:
                if r.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
                    await r.aread()
                    found = _body(r.content)
                    code = found.get("code") if isinstance(found, dict) else None
                    raise ToolServerError(
                        _refusal(code) or _of_class(found) or "ASSIST-TOOLS-REFUSED"
                    )
                if r.status_code == httpx.codes.ACCEPTED and "id" not in message:
                    return None
                if r.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
                    raise ToolServerError("ASSIST-TOOLS-FAILED", cause=f"HTTP {r.status_code}")
                if r.status_code != httpx.codes.OK:
                    raise ToolServerError("ASSIST-TOOLS-PROTOCOL", cause=f"HTTP {r.status_code}")
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > self.max_bytes:
                        raise ToolServerError("ASSIST-TOOLS-TOO-LARGE")
                kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
                sid = r.headers.get("mcp-session-id")
        except httpx.HTTPError as exc:
            raise ToolServerError("ASSIST-TOOLS-UNREACHABLE", cause=type(exc).__name__) from None
        if sid:
            session["Mcp-Session-Id"] = sid
        if "id" not in message:
            return None
        return _answer(bytes(body), kind, message["id"])

    async def _session(self, token: str, extra: Extra = None) -> dict[str, str]:
        session: dict[str, str] = {}
        result = await self._post(
            token,
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "assist-gate", "version": "1"},
                },
            },
            session,
            extra,
        )
        version = (result or {}).get("protocolVersion")
        session["MCP-Protocol-Version"] = version if isinstance(version, str) else PROTOCOL
        await self._post(
            token, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session, extra
        )
        return session

    async def list_tools(self, token: str, extra: Extra = None) -> list[dict[str, Any]]:
        """The tools of the first page; a server that pages its list is not read further."""
        session = await self._session(token, extra)
        result = await self._post(
            token,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            session,
            extra,
        )
        found = (result or {}).get("tools")
        if not isinstance(found, list):
            raise ToolServerError("ASSIST-TOOLS-PROTOCOL")
        # Anything besides the list announces more pages: the organisation must
        # see every tool of a server, so a partial list is an error.
        if set(result or {}) - {"tools", "_meta"}:
            raise ToolServerError("ASSIST-TOOLS-TOO-LARGE")
        return [t for t in found if isinstance(t, dict)]

    async def call_tool(  # noqa: PLR0913 - the call and how it is traced
        self,
        token: str,
        name: str,
        args: dict[str, Any],
        extra: Extra = None,
        *,
        correlation_id: str = "",
        idempotency_key: str = "",
        purpose: str = "",
    ) -> dict[str, Any]:
        """One tool call with the correlation id of its question.

        The correlation id goes as header and as `_meta.correlation_id`, so the
        server's audit row carries the id of the gate's row (V-07); the key is
        the card's id, so a repeated request is one call at the server too.
        `purpose` goes as `_meta.purpose`: `rights_check` marks a check of a
        group room for a member who did not ask (ASS-22-A13).
        """
        if purpose and (not correlation_id or purpose not in PURPOSES):
            raise ValueError("a purpose goes only with a correlation id and from the list")
        session = await self._session(token, extra)
        params: dict[str, Any] = {"name": name, "arguments": args}
        traced: dict[str, str] = {}
        if correlation_id:
            params["_meta"] = mcp_meta(correlation_id) | ({"purpose": purpose} if purpose else {})
            traced |= correlation_headers(correlation_id)
        if idempotency_key:
            traced["Idempotency-Key"] = idempotency_key
        result = await self._post(
            token,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
            {**session, **traced},
            extra,
        )
        if not isinstance(result, dict):
            raise ToolServerError("ASSIST-TOOLS-PROTOCOL")
        if result.get("isError"):
            found = result.get("structuredContent")
            code = found.get("error") if isinstance(found, dict) else None
            raise ToolServerError(_refusal(code) or _of_class(found) or "ASSIST-TOOLS-FAILED")
        return result


def _body(body: bytes) -> object:
    """A refusal as problem details (`code` of the suite, `class` of the kit), if any."""
    try:
        return json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None


def _answer(body: bytes, kind: str, rid: Any) -> dict[str, Any]:
    """The result of the request `rid` from a JSON body or an event stream."""
    try:
        if kind == "text/event-stream":
            found = None
            for event in body.decode().replace("\r\n", "\n").split("\n\n"):
                data = "\n".join(
                    line[5:].lstrip() for line in event.split("\n") if line.startswith("data:")
                )
                if not data:
                    continue
                msg = json.loads(data)
                if isinstance(msg, dict) and msg.get("id") == rid:
                    found = msg
            msg = found
        elif kind == "application/json":
            msg = json.loads(body)
        else:
            msg = None
    except (ValueError, UnicodeDecodeError):
        msg = None
    if not isinstance(msg, dict) or msg.get("id") != rid:
        raise ToolServerError("ASSIST-TOOLS-PROTOCOL")
    if "error" in msg:
        error = msg["error"]
        raise ToolServerError(
            _of_class(error.get("data") if isinstance(error, dict) else None)
            or "ASSIST-TOOLS-FAILED"
        )
    if not isinstance(msg.get("result"), dict):
        raise ToolServerError("ASSIST-TOOLS-PROTOCOL")
    return dict(msg["result"])
