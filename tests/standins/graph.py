"""Stand-in of the Microsoft Graph surface the assistant uses (delegated rights only).

Only the documented shapes needed here: list mail folders with well-known
names, list messages of a folder, PATCH a message (categories, flag), POST
move, POST a draft, GET calendarView. Built from the public API reference;
not checked against a live tenant.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

WELL_KNOWN = {
    "inbox": "Posteingang",
    "deleteditems": "Gelöschte Elemente",
    "archive": "Archiv",
    "junkemail": "Junk-E-Mail",
    "drafts": "Entwürfe",
    "sentitems": "Gesendete Elemente",
}


@dataclass
class GraphState:
    folders: dict[str, dict[str, Any]] = field(default_factory=dict)
    messages: dict[str, dict[str, Any]] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)
    token: str = "graph-token"

    def __post_init__(self) -> None:
        for wk, name in WELL_KNOWN.items():
            self.folders[f"id-{wk}"] = {"id": f"id-{wk}", "displayName": name, "wellKnownName": wk}

    def add_folder(self, name: str) -> str:
        fid = f"id-{name.lower()}"
        self.folders[fid] = {"id": fid, "displayName": name, "wellKnownName": None}
        return fid

    def add_message(self, mid: str, folder: str = "id-inbox") -> None:
        self.messages[mid] = {
            "id": mid,
            "internetMessageId": f"<{mid}@kunde.example>",
            "parentFolderId": folder,
            "categories": [],
            "flag": {"flagStatus": "notFlagged"},
            "isDraft": False,
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return httpx.Response(401)
        path, method = request.url.path.removeprefix("/v1.0"), request.method
        self.calls.append((method, path))
        body = json.loads(request.content) if request.content else {}
        if method == "GET" and path == "/me/mailFolders":
            return httpx.Response(200, json={"value": list(self.folders.values())})
        if method == "GET" and path.startswith("/me/mailFolders/") and path.endswith("/messages"):
            fid = path.split("/")[3]
            return httpx.Response(
                200,
                json={"value": [m for m in self.messages.values() if m["parentFolderId"] == fid]},
            )
        if path.startswith("/me/messages/"):
            parts = path.split("/")
            msg = self.messages.get(parts[3])
            if msg is None:
                return httpx.Response(404)
            if method == "PATCH":
                msg.update({k: v for k, v in body.items() if k in ("categories", "flag")})
                return httpx.Response(200, json=msg)
            if method == "POST" and parts[-1] == "move":
                msg["parentFolderId"] = body["destinationId"]
                return httpx.Response(201, json=msg)
            if method == "DELETE" and msg["isDraft"]:
                del self.messages[parts[3]]
                return httpx.Response(204)
        if method == "POST" and path == "/me/messages":
            mid = f"draft-{len(self.messages)}"
            self.messages[mid] = {
                "id": mid,
                "parentFolderId": "id-drafts",
                "isDraft": True,
                "categories": [],
                "flag": {"flagStatus": "notFlagged"},
                **body,
            }
            return httpx.Response(201, json=self.messages[mid])
        if method == "GET" and path == "/me/calendarView":
            return httpx.Response(200, json={"value": self.events})
        return httpx.Response(400, json={"error": {"code": "notSupportedHere"}})
