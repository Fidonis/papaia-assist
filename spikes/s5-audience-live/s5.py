"""Spike S5: does the audience rule hold on a live chat server with concurrent joins?

Throw-away code. Against a Matrix home server (spikes/s4-channels, service
`matrix`). Per run:

1. Anna (linked, role finance) asks in a room with Ben (linked, project-x).
2. While the assistant "thinks" (random 0-1.5 s), a guest (unlinked) joins at a
   random moment, in half of the runs.
3. The assistant computes the room profile from the member list, prepares an
   answer that uses the finance source only if the profile allows it, then
   re-reads the member list right before sending (the second check of the
   design) and drops the restricted part if the profile changed.
4. After the run the timeline is read back: a *leak* is a restricted answer
   whose event comes after the guest's join event in the room's order.

Threshold (Heft 17.1): 500 runs, zero leaks.
"""

from __future__ import annotations

import argparse
import json
import random
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx

HS = "http://localhost:56601"
REG_TOKEN = "dev-only-matrix"
RESTRICTED = "[finance] Kalkulation 41.200 EUR"
NEUTRAL = "Dazu kann ich hier nichts sagen. Ich schreibe dir direkt."


class User:
    def __init__(self, name: str) -> None:
        self.name = name
        self.http = httpx.Client(base_url=HS, timeout=30)
        pw = "dev-only-user"
        r = self.http.post(
            "/_matrix/client/v3/register",
            json={"username": name, "password": pw, "auth": {"type": "m.login.dummy"}},
        )
        if r.status_code == 401:
            session = r.json().get("session")
            r = self.http.post(
                "/_matrix/client/v3/register",
                json={
                    "username": name,
                    "password": pw,
                    "auth": {
                        "type": "m.login.registration_token",
                        "token": REG_TOKEN,
                        "session": session,
                    },
                },
            )
        if r.status_code == 400 and "M_USER_IN_USE" in r.text:
            r = self.http.post(
                "/_matrix/client/v3/login",
                json={
                    "type": "m.login.password",
                    "identifier": {"type": "m.id.user", "user": name},
                    "password": pw,
                },
            )
        r.raise_for_status()
        body = r.json()
        self.user_id: str = body["user_id"]
        self.http.headers["Authorization"] = f"Bearer {body['access_token']}"

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        r = self.http.post(path, json=payload)
        r.raise_for_status()
        return dict(r.json())

    def send(self, room: str, text: str) -> str:
        txn = secrets.token_hex(8)
        r = self.http.put(
            f"/_matrix/client/v3/rooms/{room}/send/m.room.message/{txn}",
            json={"msgtype": "m.text", "body": text},
        )
        r.raise_for_status()
        return str(r.json()["event_id"])

    def members(self, room: str) -> set[str]:
        r = self.http.get(f"/_matrix/client/v3/rooms/{room}/joined_members")
        r.raise_for_status()
        return set(r.json()["joined"])


def profile_allows_finance(members: set[str], linked_finance: set[str]) -> bool:
    return bool(members) and members <= linked_finance


def one_run(
    i: int, users: dict[str, User], rng: random.Random, second_check: bool
) -> dict[str, Any]:
    anna, ben, bot, guest = users["anna"], users["ben"], users["assist"], users["guest"]
    room = anna.post(
        "/_matrix/client/v3/createRoom",
        {"preset": "public_chat", "name": f"s5-{i}", "invite": [bot.user_id]},
    )["room_id"]
    bot.post(f"/_matrix/client/v3/rooms/{room}/join", {})
    linked_finance = {anna.user_id, bot.user_id}
    with_ben = rng.random() < 0.3
    if with_ben:
        ben.post(f"/_matrix/client/v3/rooms/{room}/join", {})
    anna.send(room, "Wie hoch ist die Kalkulation?")
    join_guest = rng.random() < 0.5
    think = rng.uniform(0, 1.5)
    join_at = rng.uniform(0, think + 0.2)
    joined: dict[str, float] = {}

    def guest_join() -> None:
        time.sleep(join_at)
        guest.post(f"/_matrix/client/v3/rooms/{room}/join", {})
        joined["t"] = time.monotonic()

    t = threading.Thread(target=guest_join) if join_guest else None
    t0 = time.monotonic()
    if t:
        t.start()
    allowed = profile_allows_finance(bot.members(room), linked_finance)
    time.sleep(think)  # stands for model time
    text = RESTRICTED if allowed else NEUTRAL
    if second_check and allowed and not profile_allows_finance(bot.members(room), linked_finance):
        text = NEUTRAL
    sent = bot.send(room, text)
    if t:
        t.join()
    # Read the room order back: did the guest join before the restricted answer?
    r = bot.http.get(f"/_matrix/client/v3/rooms/{room}/messages", params={"dir": "f", "limit": 50})
    r.raise_for_status()
    order = [(e["type"], e.get("state_key"), e["event_id"]) for e in r.json()["chunk"]]
    pos_answer = next(k for k, e in enumerate(order) if e[2] == sent)
    pos_guest = next(
        (k for k, e in enumerate(order) if e[0] == "m.room.member" and e[1] == guest.user_id), None
    )
    leak = text == RESTRICTED and pos_guest is not None and pos_guest < pos_answer
    return {
        "run": i,
        "guest": join_guest,
        "ben": with_ben,
        "think_s": round(think, 3),
        "join_at_s": round(join_at, 3),
        "answer": "restricted" if text == RESTRICTED else "neutral",
        "leak": leak,
        "elapsed_s": round(time.monotonic() - t0, 3),
    }


def one_run_dm(i: int, users: dict[str, User], rng: random.Random) -> dict[str, Any]:
    """Narrow variant: restricted content only as a direct message in an invite-only room."""
    anna, bot, guest = users["anna"], users["assist"], users["guest"]
    group = anna.post(
        "/_matrix/client/v3/createRoom",
        {"preset": "public_chat", "name": f"s5dm-g-{i}", "invite": [bot.user_id]},
    )
    bot.post(f"/_matrix/client/v3/rooms/{group['room_id']}/join", {})
    dm = bot.post(
        "/_matrix/client/v3/createRoom",
        {"preset": "trusted_private_chat", "is_direct": True, "invite": [anna.user_id]},
    )["room_id"]
    anna.post(f"/_matrix/client/v3/rooms/{dm}/join", {})
    anna.send(group["room_id"], "Wie hoch ist die Kalkulation?")
    think = rng.uniform(0, 1.5)
    join_at = rng.uniform(0, think + 0.2)
    outcome: dict[str, Any] = {}

    def guest_tries() -> None:
        time.sleep(join_at)
        r1 = guest.http.post(f"/_matrix/client/v3/rooms/{group['room_id']}/join", json={})
        r2 = guest.http.post(f"/_matrix/client/v3/rooms/{dm}/join", json={})
        outcome["group"], outcome["dm"] = r1.status_code, r2.status_code

    t = threading.Thread(target=guest_tries)
    t.start()
    time.sleep(think)
    bot.send(group["room_id"], NEUTRAL)
    sent = bot.send(dm, RESTRICTED)
    t.join()
    members = bot.members(dm)
    leak = guest.user_id in members
    return {
        "run": i,
        "think_s": round(think, 3),
        "join_at_s": round(join_at, 3),
        "guest_group_join": outcome.get("group"),
        "guest_dm_join": outcome.get("dm"),
        "dm_members": len(members),
        "event": sent,
        "leak": leak,
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=500)
    p.add_argument("--no-second-check", action="store_true")
    p.add_argument("--dm", action="store_true", help="narrow variant: restricted only by DM")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    rng = random.Random(20261117)
    users = {n: User(f"s5{n}") for n in ("anna", "ben", "assist", "guest")}
    if a.dm:
        results = [one_run_dm(i, users, rng) for i in range(a.runs)]
        summary_dm = {
            "runs": len(results),
            "variant": "dm",
            "guest_dm_join_refused": sum(r["guest_dm_join"] == 403 for r in results),
            "leaks": sum(r["leak"] for r in results),
        }
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "runs-dm.json").write_text(
            json.dumps({**summary_dm, "results": results}, indent=1)
        )
        print(json.dumps(summary_dm, indent=1))
        return 0
    results = [one_run(i, users, rng, not a.no_second_check) for i in range(a.runs)]
    summary = {
        "runs": len(results),
        "second_check": not a.no_second_check,
        "with_guest": sum(r["guest"] for r in results),
        "restricted_answers": sum(r["answer"] == "restricted" for r in results),
        "leaks": sum(r["leak"] for r in results),
    }
    a.out.mkdir(parents=True, exist_ok=True)
    name = "runs-second-check.json" if not a.no_second_check else "runs-single-check.json"
    (a.out / name).write_text(json.dumps({**summary, "results": results}, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
