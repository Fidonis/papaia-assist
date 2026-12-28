"""Channel contract suite against the Matrix test server of spike S4 (AR-01)."""

from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from app.channels.matrix import MARK_KEY, MatrixProvider

from .suite import run

pytestmark = [pytest.mark.live, pytest.mark.stack]

HS = "http://127.0.0.1:56601"
REG_TOKEN = "dev-only-matrix"  # fixed value of spikes/s4-channels/docker-compose.yml
PW = "dev-only-user"


def account(name: str) -> tuple[str, httpx.Client]:
    c = httpx.Client(base_url=HS, timeout=30)
    try:
        return _login(name, c)
    except Exception:
        c.close()
        raise


def _login(name: str, c: httpx.Client) -> tuple[str, httpx.Client]:
    body: dict[str, Any] = {"username": name, "password": PW, "auth": {"type": "m.login.dummy"}}
    r = c.post("/_matrix/client/v3/register", json=body)
    if r.status_code == 401:  # noqa: PLR2004
        body["auth"] = {
            "type": "m.login.registration_token",
            "token": REG_TOKEN,
            "session": r.json().get("session"),
        }
        r = c.post("/_matrix/client/v3/register", json=body)
    if r.status_code == 400 and "M_USER_IN_USE" in r.text:  # noqa: PLR2004
        r = c.post(
            "/_matrix/client/v3/login",
            json={
                "type": "m.login.password",
                "identifier": {"type": "m.id.user", "user": name},
                "password": PW,
            },
        )
    r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return str(r.json()["user_id"]), c


class MatrixHarness:
    def __init__(self) -> None:
        tag = secrets.token_hex(3)
        self.users = {n: account(f"c{tag}{n}") for n in ("anna", "ben", "guest", "assist")}
        self.own_id = self.users["assist"][0]
        self.person, self.other, self.guest = (self.users[n][0] for n in ("anna", "ben", "guest"))
        self.provider = MatrixProvider(
            self.users["assist"][1], instance="matrix-test", own_id=self.own_id
        )
        self._client = {uid: c for uid, c in self.users.values()}

    def close(self) -> None:
        for c in self._client.values():
            c.close()

    def _r(self, room: str) -> str:
        return f"/_matrix/client/v3/rooms/{quote(room, safe='')}"

    def new_room(self) -> str:
        anna = self._client[self.person]
        room = anna.post(
            "/_matrix/client/v3/createRoom",
            json={"preset": "public_chat", "invite": [self.own_id, self.other]},
        ).json()["room_id"]
        for uid in (self.own_id, self.other):
            self._client[uid].post(f"{self._r(room)}/join", json={}).raise_for_status()
        return str(room)

    def say(
        self,
        who: str,
        room: str,
        text: str,
        *,
        mention_assistant: bool = False,
        reply_to: str | None = None,
    ) -> str:
        content: dict[str, Any] = {"msgtype": "m.text", "body": text}
        if mention_assistant:
            content["m.mentions"] = {"user_ids": [self.own_id]}
        if reply_to:
            content["m.relates_to"] = {"m.in_reply_to": {"event_id": reply_to}}
        txn = secrets.token_hex(6)
        r = self._client[who].put(f"{self._r(room)}/send/m.room.message/{txn}", json=content)
        r.raise_for_status()
        return str(r.json()["event_id"])

    def rename(self, who: str, room: str, display_name: str) -> None:
        self._client[who].put(
            f"{self._r(room)}/state/m.room.member/{quote(who, safe='')}",
            json={"membership": "join", "displayname": display_name},
        ).raise_for_status()

    def join(self, who: str, room: str) -> None:
        self._client[who].post(f"{self._r(room)}/join", json={}).raise_for_status()

    def leave(self, who: str, room: str) -> None:
        self._client[who].post(f"{self._r(room)}/leave", json={}).raise_for_status()

    def _messages(self, room: str) -> list[dict[str, Any]]:
        r = self._client[self.person].get(
            f"{self._r(room)}/messages", params={"dir": "b", "limit": 100}
        )
        return list(r.json()["chunk"])

    def mark_of(self, room: str, message_id: str) -> dict[str, str]:
        for e in self._messages(room):
            if e["event_id"] == message_id:
                return dict(e["content"].get(MARK_KEY, {}))
        return {}

    def count_with_text(self, room: str, text: str) -> int:
        return sum(
            1
            for e in self._messages(room)
            if e.get("type") == "m.room.message" and e["content"].get("body") == text
        )


def test_matrix_passes_the_channel_contract_suite() -> None:
    h = MatrixHarness()
    try:
        results = run(h)
    finally:
        h.close()
    failed = [(r.name, r.note) for r in results if not r.ok]
    assert failed == []
    assert len(results) == 9  # noqa: PLR2004
