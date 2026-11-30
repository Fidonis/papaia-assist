"""A small terminal chat over Matrix for the demonstration.

Usage: uv run --locked python scripts/chat.py anna|ben dm|group
Reads DEMO_* settings from the file written by scripts/demo_chat_setup.py
(path in DEMO_STATE, default /tmp/papaia-assist-demo/env). Type a message and
press Enter; messages of others in the room are shown as they arrive. In the
group room, start with the name of the assistant ("Fido,") to address the assistant. Ctrl-D ends.
"""

from __future__ import annotations

import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

import httpx

HS = "http://127.0.0.1:56601"


def settings() -> dict[str, str]:
    path = Path(os.environ.get("DEMO_STATE", "/tmp/papaia-assist-demo/env"))  # noqa: S108
    out = {}
    for line in path.read_text().splitlines():
        k, _, v = line.partition("=")
        out[k] = v
    return out


def follow(c: httpx.Client, room: str, me: str) -> None:
    since = c.get("/_matrix/client/v3/sync", params={"timeout": 0}).json()["next_batch"]
    while True:
        r = c.get("/_matrix/client/v3/sync", params={"since": since, "timeout": 25000}, timeout=40)
        body = r.json()
        since = body["next_batch"]
        events = body.get("rooms", {}).get("join", {}).get(room, {}).get("timeline", {})
        for e in events.get("events", []):
            if e.get("type") == "m.room.message" and e.get("sender") != me:
                who = e["sender"].split(":")[0].lstrip("@")
                print(f"\n[{who}] {e['content'].get('body', '')}\n> ", end="", flush=True)


def main() -> int:
    person, which = sys.argv[1], sys.argv[2]
    s = settings()
    token = s[f"DEMO_{person.upper()}_TOKEN"]
    room = s["DEMO_DM_ROOM" if which == "dm" else "DEMO_GROUP_ROOM"]
    vera = s["ASSIST_CHANNEL_ACCOUNT"]
    c = httpx.Client(base_url=HS, timeout=30, headers={"Authorization": f"Bearer {token}"})
    me = c.get("/_matrix/client/v3/account/whoami").json()["user_id"]
    threading.Thread(target=follow, args=(c, room, me), daemon=True).start()
    print(f"{me} in {which}. Type a message, Ctrl-D ends.")
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        body: dict[str, Any] = {"msgtype": "m.text", "body": text}
        if text.lower().startswith(os.environ.get("ASSIST_ASSISTANT_NAME", "Fido").lower()):
            body["m.mentions"] = {"user_ids": [vera]}
        c.put(
            f"/_matrix/client/v3/rooms/{room}/send/m.room.message/{uuid.uuid4().hex}", json=body
        ).raise_for_status()
        print("> ", end="", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
