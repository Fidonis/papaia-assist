"""Channel provider for Matrix (client-server API v3).

The access token of the assistant's account comes from the gate; this module
never stores it. Sending uses the idempotency key as transaction id, so the
homeserver itself drops a repeated send of the same key. Mentions come from
`m.mentions` (intentional mentions); the sender id is the server-set MXID.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from app.channels.contract import ChannelEvent, validate

MARK_KEY = "de.fidonis.assist.mark"


class MatrixProvider:
    def __init__(self, client: httpx.Client, *, instance: str, own_id: str) -> None:
        self.client = client
        self.instance = instance
        self.own_id = own_id
        self._own_events: set[str] = set()

    def _room(self, room: str) -> str:
        return f"/_matrix/client/v3/rooms/{quote(room, safe='')}"

    def events(self, room: str, since: str | None = None) -> list[ChannelEvent]:
        params: dict[str, Any] = {"dir": "f", "limit": 100}
        if since:
            params["from"] = since
        r = self.client.get(f"{self._room(room)}/messages", params=params)
        r.raise_for_status()
        out = []
        for e in r.json().get("chunk", []):
            ev = self._event(room, e)
            if ev is not None:
                out.append(validate(ev))
        return out

    def _event(self, room: str, e: dict[str, Any]) -> ChannelEvent | None:
        content = e.get("content", {})
        if e.get("type") == "m.room.member":
            kind = {"join": "join", "leave": "leave", "ban": "leave"}.get(
                content.get("membership", "")
            )
            if kind is None:
                return None
            return ChannelEvent(
                self.instance,
                room,
                e["state_key"],
                content.get("displayname") or e["state_key"],
                kind,
                e["event_id"],
            )
        if e.get("type") != "m.room.message" or e.get("sender") == self.own_id:
            return None
        relates = content.get("m.relates_to", {})
        reply_id = relates.get("m.in_reply_to", {}).get("event_id")
        kind = "edit" if relates.get("rel_type") == "m.replace" else "message"
        return ChannelEvent(
            instance=self.instance,
            room=room,
            sender_id=e["sender"],
            display_name=e["sender"],
            kind=kind,
            message_id=e["event_id"],
            text=str(content.get("body", "")),
            mentions=frozenset(content.get("m.mentions", {}).get("user_ids", [])),
            reply_to_own=reply_id in self._own_events if reply_id else False,
        )

    def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str:
        txn = quote(key, safe="")
        body = {"msgtype": "m.notice", "body": text, "m.mentions": {}, MARK_KEY: meta}
        try:
            r = self.client.put(f"{self._room(room)}/send/m.room.message/{txn}", json=body)
        except httpx.ConnectError as exc:
            raise ConnectionError("not delivered") from exc
        if r.status_code >= 500:  # noqa: PLR2004
            raise TimeoutError("unclear outcome")
        r.raise_for_status()
        event_id = str(r.json()["event_id"])
        self._own_events.add(event_id)
        return event_id

    def react(self, room: str, message_id: str, reaction: str) -> None:
        body = {
            "m.relates_to": {"rel_type": "m.annotation", "event_id": message_id, "key": reaction}
        }
        txn = quote(f"react-{message_id}-{reaction}", safe="")
        self.client.put(f"{self._room(room)}/send/m.reaction/{txn}", json=body).raise_for_status()

    def wait(self, since: str | None, timeout_ms: int = 5000) -> tuple[str, list[ChannelEvent]]:
        """Long-poll for new events; returns the next sync token and the events."""
        params: dict[str, Any] = {"timeout": timeout_ms}
        if since:
            params["since"] = since
        r = self.client.get(
            "/_matrix/client/v3/sync", params=params, timeout=timeout_ms / 1000 + 10
        )
        r.raise_for_status()
        body = r.json()
        out = []
        for room, data in body.get("rooms", {}).get("join", {}).items():
            for e in data.get("timeline", {}).get("events", []):
                ev = self._event(room, e)
                if ev is not None:
                    out.append(validate(ev))
        return str(body["next_batch"]), out

    def typing(self, room: str, *, seconds: int = 30) -> None:
        """Show the input indicator (NF-01)."""
        r = self.client.put(
            f"{self._room(room)}/typing/{quote(self.own_id, safe='')}",
            json={"typing": True, "timeout": seconds * 1000},
        )
        r.raise_for_status()

    def stop_typing(self, room: str) -> None:
        r = self.client.put(
            f"{self._room(room)}/typing/{quote(self.own_id, safe='')}", json={"typing": False}
        )
        r.raise_for_status()

    def members(self, room: str) -> set[str]:
        r = self.client.get(f"{self._room(room)}/joined_members")
        r.raise_for_status()
        return set(r.json().get("joined", {}))
