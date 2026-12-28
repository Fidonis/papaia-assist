"""Channel contract suite against the Zulip test server of spike S4 (AR-01)."""

from __future__ import annotations

import json
import secrets
import time
from typing import Any

import httpx
import pytest

from app.channels.zulip import ZulipProvider

from .suite import run

pytestmark = [pytest.mark.live, pytest.mark.stack]

BASE = "http://localhost:56603"
HOST = {"Host": "zulip.localhost:56603"}
PW = "dev-only-user"  # fixed test accounts of spikes/s4-channels/README.md


def client(email: str) -> tuple[str, httpx.Client]:
    key = httpx.post(
        f"{BASE}/api/v1/fetch_api_key", headers=HOST, data={"username": email, "password": PW}
    ).json()
    return str(key["user_id"]), httpx.Client(
        base_url=BASE, headers=HOST, auth=(email, key["api_key"]), timeout=30
    )


class ZulipHarness:
    def __init__(self) -> None:
        self.users = {n: client(f"{n}@example.test") for n in ("anna", "ben", "guest", "assist")}
        self.own_id, self.person, self.other, self.guest = (
            self.users[n][0] for n in ("assist", "anna", "ben", "guest")
        )
        self._c = {uid: c for uid, c in self.users.values()}
        self.provider = ZulipProvider(
            self._c[self.own_id], instance="zulip-test", own_id=self.own_id
        )
        self._stream = ""

    def close(self) -> None:
        for c in self._c.values():
            c.close()

    def _call(self, who: str, method: str, path: str, **kw: Any) -> dict[str, Any]:
        for _ in range(10):
            body = dict(self._c[who].request(method, f"/api/v1{path}", **kw).json())
            if body.get("code") != "RATE_LIMIT_HIT":
                break
            time.sleep(float(body.get("retry-after", 5)) + 0.5)
        assert body.get("result") == "success", body
        return body

    def new_room(self) -> str:
        self._stream = f"c-{secrets.token_hex(3)}"
        self._call(
            self.person,
            "POST",
            "/users/me/subscriptions",
            data={
                "subscriptions": json.dumps([{"name": self._stream}]),
                "invite_only": "true",
                "principals": json.dumps([int(self.person), int(self.other), int(self.own_id)]),
            },
        )
        sid = self._call(self.person, "GET", "/get_stream_id", params={"stream": self._stream})[
            "stream_id"
        ]
        return f"{sid}/t"

    def say(
        self,
        who: str,
        room: str,
        text: str,
        *,
        mention_assistant: bool = False,
        reply_to: str | None = None,
    ) -> str:
        sid, topic = room.split("/", 1)
        content = f"@**assist** {text}" if mention_assistant else text
        if reply_to:
            content = f"[Antwort](#narrow/channel/{sid}/near/{reply_to}) {content}"
        return str(
            self._call(
                who,
                "POST",
                "/messages",
                data={"type": "stream", "to": int(sid), "topic": topic, "content": content},
            )["id"]
        )

    def rename(self, who: str, room: str, display_name: str) -> None:
        self._call(who, "PATCH", "/settings", data={"full_name": display_name})

    def join(self, who: str, room: str) -> None:
        self._call(
            self.person,
            "POST",
            "/users/me/subscriptions",
            data={
                "subscriptions": json.dumps([{"name": self._stream}]),
                "principals": json.dumps([int(who)]),
            },
        )

    def leave(self, who: str, room: str) -> None:
        self._call(
            self.person,
            "DELETE",
            "/users/me/subscriptions",
            data={
                "subscriptions": json.dumps([self._stream]),
                "principals": json.dumps([int(who)]),
            },
        )
        time.sleep(0.5)

    def mark_of(self, room: str, message_id: str) -> dict[str, str]:
        return {}

    def count_with_text(self, room: str, text: str) -> int:
        sid, topic = room.split("/", 1)
        narrow = [
            {"operator": "channel", "operand": int(sid)},
            {"operator": "topic", "operand": topic},
        ]
        msgs = self._call(
            self.person,
            "GET",
            "/messages",
            params={
                "anchor": "newest",
                "num_before": 100,
                "num_after": 0,
                "narrow": json.dumps(narrow),
                "apply_markdown": "false",
            },
        )["messages"]
        return sum(1 for m in msgs if m.get("content") == text)


def test_zulip_passes_the_channel_contract_suite() -> None:
    h = ZulipHarness()
    try:
        results = run(h)
        h.rename(h.guest, "", "Guest")
    finally:
        h.close()
    assert [(r.name, r.note) for r in results if not r.ok] == []
