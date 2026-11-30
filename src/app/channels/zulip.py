"""Channel provider for Zulip (REST API v1).

A room is a stream and topic (`<stream_id>/<topic>`). The sender id is the
server-set `sender_id`; mentions come from the `mentioned` flag. Joins and
leaves arrive as `peer_add` and `peer_remove` in the provider's event queue.
Zulip has no idempotency key for sending and no metadata field: the provider
records its own sends by key, and the machine-readable mark (DS-02) is not
available in this channel.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.channels.contract import ChannelEvent, validate


class ZulipProvider:
    marks_supported = False

    def __init__(self, client: httpx.Client, *, instance: str, own_id: str) -> None:
        self.client = client
        self.instance = instance
        self.own_id = own_id
        self._sent: dict[str, str] = {}
        self._own_ids: set[str] = set()
        q = self._call(
            "POST",
            "/register",
            data={"event_types": json.dumps(["subscription"]), "all_public_streams": "false"},
        )
        self._queue, self._last = q["queue_id"], -1
        self._members: list[ChannelEvent] = []

    def _call(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        try:
            r = self.client.request(method, f"/api/v1{path}", **kw)
        except httpx.ConnectError as exc:
            raise ConnectionError("not delivered") from exc
        if r.status_code >= 500:  # noqa: PLR2004
            raise TimeoutError("unclear outcome")
        body = dict(r.json())
        if body.get("result") != "success":
            raise RuntimeError(f"{path}: {body.get('code')}")
        return body

    @staticmethod
    def _split(room: str) -> tuple[int, str]:
        sid, _, topic = room.partition("/")
        return int(sid), topic

    def _poll_members(self, room: str) -> None:
        sid, _ = self._split(room)
        evs = self._call(
            "GET",
            "/events",
            params={"queue_id": self._queue, "last_event_id": self._last, "dont_block": "true"},
        )["events"]
        for e in evs:
            self._last = max(self._last, e["id"])
            if e.get("type") != "subscription" or e.get("op") not in ("peer_add", "peer_remove"):
                continue
            if sid not in e.get("stream_ids", []):
                continue
            for uid in e.get("user_ids", []):
                kind = "join" if e["op"] == "peer_add" else "leave"
                self._members.append(
                    ChannelEvent(
                        self.instance, room, str(uid), str(uid), kind, f"sub-{e['id']}-{uid}"
                    )
                )

    def events(self, room: str, since: str | None = None) -> list[ChannelEvent]:
        sid, topic = self._split(room)
        narrow = [{"operator": "channel", "operand": sid}, {"operator": "topic", "operand": topic}]
        msgs = self._call(
            "GET",
            "/messages",
            params={
                "anchor": "oldest",
                "num_before": 0,
                "num_after": 200,
                "narrow": json.dumps(narrow),
                "apply_markdown": "false",
            },
        )["messages"]
        out = []
        for m in msgs:
            if str(m["sender_id"]) == self.own_id:
                continue
            out.append(
                validate(
                    ChannelEvent(
                        instance=self.instance,
                        room=room,
                        sender_id=str(m["sender_id"]),
                        display_name=str(m.get("sender_full_name", "")),
                        kind="message",
                        message_id=str(m["id"]),
                        text=str(m.get("content", "")),
                        mentions=frozenset({self.own_id})
                        if "mentioned" in m.get("flags", [])
                        else frozenset(),
                        reply_to_own=any(
                            f"near/{i}" in str(m.get("content", "")) for i in self._own_ids
                        ),
                    )
                )
            )
        self._poll_members(room)
        return out + [e for e in self._members if e.room == room]

    def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str:
        if key in self._sent:
            return self._sent[key]
        sid, topic = self._split(room)
        mid = str(
            self._call(
                "POST",
                "/messages",
                data={"type": "stream", "to": sid, "topic": topic, "content": text},
            )["id"]
        )
        self._sent[key] = mid
        self._own_ids.add(mid)
        return mid

    def react(self, room: str, message_id: str, reaction: str) -> None:
        self._call("POST", f"/messages/{message_id}/reactions", data={"emoji_name": reaction})

    def members(self, room: str) -> set[str]:
        sid, _ = self._split(room)
        return {str(u) for u in self._call("GET", f"/streams/{sid}/members")["subscribers"]}
