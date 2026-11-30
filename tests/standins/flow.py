"""Stand-in of papaia Flow as the gate calls it: the lists for a caller and the start.

Only what the gate uses, after Flow's assistant channel (Flow ADR 0150):

- `GET /api/v1/workflows?startable=true&channel=conversation`: the workflows
  Flow released for a conversation that the caller may see and start;
- `GET /api/v1/exposed/workflows`: the example phrases of the chat trigger;
- `POST /api/v1/runs` with `channel: conversation`, the person's token for the
  audience `flow` and an idempotency key per subject. Unknown fields are
  refused; a workflow that is missing, not shared or not startable from a
  conversation always gets the same 403.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import jwt

CONVERSATION = {"startable": "true", "channel": "conversation"}
NOT_STARTABLE = "FLOW-CONVERSATION-NOT-STARTABLE"
START_FIELDS = {"workflow", "input", "channel"}


class StandInFlow:
    def __init__(self, *entries: dict[str, Any]) -> None:
        self.entries = list(entries)
        # workflow -> persons who may start it; a workflow not named: everyone
        self.runners: dict[str, set[str]] = {}
        # Workflows whose release in Flow does not open them for a conversation.
        self.not_startable: set[str] = set()
        # Workflows Flow lists for a conversation but refuses to start (a race).
        self.refuse: set[str] = set()
        self.runs: list[dict[str, Any]] = []
        self.keys: dict[tuple[str, str], dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []  # (subject, path)
        self.down = False
        self.examples_down = False
        # workflow -> digest the chat list reports, as if it lagged behind a release
        self.exposed_digest: dict[str, str] = {}

    def _may(self, sub: str, workflow: str) -> bool:
        return sub in self.runners.get(workflow, {sub})

    def _startable(self, sub: str, workflow: object) -> bool:
        known = {e["workflow"] for e in self.entries}
        return (
            workflow in known
            and workflow not in self.not_startable
            and self._may(sub, str(workflow))
        )

    def _conversation(self, sub: str) -> httpx.Response:
        listed = [
            {
                "workflow": e["workflow"],
                "title": e.get("title"),
                "description": e.get("description"),
                "input_schema": e.get("input_schema"),
                "reply": bool(e.get("reply")),
                "digest": e.get("digest"),
                "version": e.get("version", 1),
            }
            for e in self.entries
            if self._startable(sub, e["workflow"])
        ]
        return httpx.Response(200, json={"channel": "conversation", "workflows": listed})

    def _exposed(self, sub: str) -> httpx.Response:
        if self.examples_down:
            return httpx.Response(503, json={"code": "FLOW-API-UNAVAILABLE"})
        mine = [
            {
                **{k: v for k, v in e.items() if k != "reply"},
                "digest": self.exposed_digest.get(e["workflow"], e.get("digest")),
            }
            for e in self.entries
            if self._may(sub, e["workflow"])
        ]
        return httpx.Response(200, json={"workflows": mine})

    def _start(self, sub: str, request: httpx.Request) -> httpx.Response:
        key = request.headers.get("idempotency-key", "")
        if not key:
            return httpx.Response(400, json={"code": "FLOW-API-IDEMPOTENCY-KEY-REQUIRED"})
        body = json.loads(request.content)
        if set(body) - START_FIELDS or body.get("channel") not in (None, "conversation"):
            return httpx.Response(400, json={"code": "FLOW-API-INVALID-REQUEST"})
        workflow = body.get("workflow")
        if body.get("channel") == "conversation" and (
            not self._startable(sub, workflow) or workflow in self.refuse
        ):
            return httpx.Response(403, json={"code": NOT_STARTABLE})
        known = {e["workflow"] for e in self.entries}
        if workflow not in known or not self._may(sub, str(workflow)):
            return httpx.Response(404, json={"code": "FLOW-API-NOT-FOUND"})
        if (sub, key) in self.keys:
            return httpx.Response(
                201, json=self.keys[(sub, key)], headers={"Idempotency-Replayed": "true"}
            )
        self.runs.append({"by": sub, **body})
        answer = {"run_id": len(self.runs)}
        self.keys[(sub, key)] = answer
        return httpx.Response(201, json=answer)

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        raw = request.headers.get("authorization", "").removeprefix("Bearer ")
        try:
            claims = jwt.decode(raw, options={"verify_signature": False})
        except jwt.PyJWTError:
            return httpx.Response(401, json={"code": "FLOW-API-UNAUTHENTICATED"})
        aud = claims.get("aud")
        if "flow" not in (aud if isinstance(aud, list) else [aud]):
            return httpx.Response(401, json={"code": "FLOW-API-UNAUTHENTICATED"})
        sub, path = str(claims["sub"]), request.url.path
        self.calls.append((sub, path))
        query = dict(request.url.params)
        if request.method == "GET" and path == "/api/v1/workflows":
            if query != CONVERSATION:
                return httpx.Response(400, json={"code": "FLOW-API-INVALID-REQUEST"})
            return self._conversation(sub)
        if request.method == "GET" and path == "/api/v1/exposed/workflows":
            return self._exposed(sub)
        if request.method == "POST" and path == "/api/v1/runs":
            return self._start(sub, request)
        return httpx.Response(404, json={"code": "FLOW-API-NOT-FOUND"})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handler), base_url="http://flow.test"
        )
