"""Channel contract suite against the Nextcloud Talk test server of spike S4 (AR-01)."""

from __future__ import annotations

import secrets
from typing import Any

import httpx
import pytest

from app.channels.talk import API, TalkProvider

from .suite import run

pytestmark = [pytest.mark.live, pytest.mark.stack]

BASE = "http://localhost:56602"
PW = "dev-only-user"  # fixed test accounts of spikes/s4-channels/README.md
H = {"OCS-APIRequest": "true", "Accept": "application/json"}


class TalkHarness:
    def __init__(self) -> None:
        self._c = {
            u: httpx.Client(base_url=BASE, auth=(u, PW), headers=H, timeout=30)
            for u in ("anna", "ben", "guest", "assist")
        }
        self.own_id, self.person, self.other, self.guest = "assist", "anna", "ben", "guest"
        self.provider = TalkProvider(self._c["assist"], instance="talk-test", own_id="assist")

    def close(self) -> None:
        for c in self._c.values():
            c.close()

    def _call(self, who: str, method: str, path: str, **kw: Any) -> Any:
        r = self._c[who].request(method, f"{API}{path}", **kw)
        r.raise_for_status()
        return r.json()["ocs"]["data"]

    def new_room(self) -> str:
        room = self._call(
            "anna",
            "POST",
            "/v4/room",
            json={"roomType": 2, "roomName": f"c-{secrets.token_hex(3)}"},
        )
        for u in ("ben", "assist"):
            self._call(
                "anna",
                "POST",
                f"/v4/room/{room['token']}/participants",
                json={"newParticipant": u, "source": "users"},
            )
        return str(room["token"])

    def say(
        self,
        who: str,
        room: str,
        text: str,
        *,
        mention_assistant: bool = False,
        reply_to: str | None = None,
    ) -> str:
        body: dict[str, Any] = {"message": f"@assist {text}" if mention_assistant else text}
        if reply_to:
            body["replyTo"] = int(reply_to)
        return str(self._call(who, "POST", f"/v1/chat/{room}", json=body)["id"])

    def rename(self, who: str, room: str, display_name: str) -> None:
        self._c[who].put(
            f"/ocs/v2.php/cloud/users/{who}", data={"key": "displayname", "value": display_name}
        ).raise_for_status()

    def join(self, who: str, room: str) -> None:
        self._call(
            "anna",
            "POST",
            f"/v4/room/{room}/participants",
            json={"newParticipant": who, "source": "users"},
        )

    def leave(self, who: str, room: str) -> None:
        att = next(
            p["attendeeId"]
            for p in self._call("anna", "GET", f"/v4/room/{room}/participants")
            if p["actorId"] == who
        )
        self._call("anna", "DELETE", f"/v4/room/{room}/attendees", params={"attendeeId": att})

    def mark_of(self, room: str, message_id: str) -> dict[str, str]:
        return {}

    def count_with_text(self, room: str, text: str) -> int:
        msgs = self._call(
            "anna", "GET", f"/v1/chat/{room}", params={"lookIntoFuture": 0, "limit": 100}
        )
        return sum(1 for m in msgs if m.get("message") == text)


def test_talk_passes_the_channel_contract_suite() -> None:
    h = TalkHarness()
    try:
        results = run(h)
        h.rename("guest", "", "guest")
    finally:
        h.close()
    assert [(r.name, r.note) for r in results if not r.ok] == []
