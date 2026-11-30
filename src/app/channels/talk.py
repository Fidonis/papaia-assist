"""Channel provider for Nextcloud Talk (OCS chat API).

Room is the conversation token, the sender id is the server-set `actorId`.
Mentions come from `messageParameters`; joins and leaves from the system
messages `user_added` and `user_removed`. The idempotency key goes into
`referenceId` (as a SHA-256), and before sending the provider looks for a
message of its own with that reference, so a repeated send of the same key
does not post twice. Talk has no field for metadata: the machine-readable
mark (DS-02) is not available in this channel.
"""

from __future__ import annotations

import hashlib
from typing import Any

import httpx

from app.channels.contract import ChannelEvent, validate

API = "/ocs/v2.php/apps/spreed/api"


def reference(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class TalkProvider:
    marks_supported = False

    def __init__(self, client: httpx.Client, *, instance: str, own_id: str) -> None:
        self.client = client
        self.instance = instance
        self.own_id = own_id

    def _call(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = self.client.request(method, f"{API}{path}", **kw)
        except httpx.ConnectError as exc:
            raise ConnectionError("not delivered") from exc
        if r.status_code >= 500:  # noqa: PLR2004
            raise TimeoutError("unclear outcome")
        r.raise_for_status()
        return r.json()["ocs"]["data"]

    def _history(self, room: str) -> list[dict[str, Any]]:
        data = self._call("GET", f"/v1/chat/{room}", params={"lookIntoFuture": 0, "limit": 100})
        return sorted(data, key=lambda m: m["id"])

    def events(self, room: str, since: str | None = None) -> list[ChannelEvent]:
        out = []
        for m in self._history(room):
            ev = self._event(room, m)
            if ev is not None:
                out.append(validate(ev))
        return out

    def _event(self, room: str, m: dict[str, Any]) -> ChannelEvent | None:
        if m.get("messageType") == "system":
            kind = {"user_added": "join", "user_removed": "leave"}.get(m.get("systemMessage", ""))
            user = (m.get("messageParameters") or {}).get("user", {})
            if kind is None or not user.get("id"):
                return None
            return ChannelEvent(
                self.instance, room, str(user["id"]), str(user.get("name", "")), kind, str(m["id"])
            )
        if m.get("messageType") != "comment" or m.get("actorId") == self.own_id:
            return None
        params = m.get("messageParameters") or {}
        mentions = frozenset(
            str(p.get("id"))
            for p in (params.values() if isinstance(params, dict) else [])
            if p.get("type") == "user"
        )
        parent = m.get("parent") or {}
        return ChannelEvent(
            instance=self.instance,
            room=room,
            sender_id=str(m["actorId"]),
            display_name=str(m.get("actorDisplayName", "")),
            kind="message",
            message_id=str(m["id"]),
            text=str(m.get("message", "")),
            mentions=mentions,
            reply_to_own=parent.get("actorId") == self.own_id if parent else False,
        )

    def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str:
        ref = reference(key)
        for m in self._history(room):
            if m.get("referenceId") == ref and m.get("actorId") == self.own_id:
                return str(m["id"])
        data = self._call("POST", f"/v1/chat/{room}", json={"message": text, "referenceId": ref})
        return str(data["id"])

    def react(self, room: str, message_id: str, reaction: str) -> None:
        self._call("POST", f"/v1/reaction/{room}/{message_id}", json={"reaction": reaction})

    def members(self, room: str) -> set[str]:
        return {str(p["actorId"]) for p in self._call("GET", f"/v4/room/{room}/participants")}
