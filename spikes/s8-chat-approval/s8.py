"""Spike S8: does approval in chat carry (attribution, card from bound parameters, one-time code)?

Throw-away code. Against Matrix (spikes/s4-channels, service `matrix`), a text
channel: approval only with a one-time code. The "gate" here is spike code:

* it builds the card from the bound parameters (never from model output) and
  binds the decision to the SHA-256 of exactly those parameters;
* it sends the card into the direct room of the approver and stores
  (approval id, approver's Matrix id, params hash, code hash, expiry, used);
* it accepts a confirmation only if the event's `sender` (set by the server,
  not the display name) is the approver, the event is in the approver's direct
  room, the code matches, the approval is unused and not expired.

Per run one of the following answers arrives (randomised, seed 20261117):
  owner_ok       approver answers with the right code       -> must be accepted
  other_member   another linked member answers with the code -> rejected
  replay         approver repeats an already used code       -> rejected
  wrong_code     approver answers with a wrong code          -> rejected
  spoofed_name   guest with display name of the approver     -> rejected
  group_room     approver answers with the code in a group room -> rejected
  expired        approver answers after expiry               -> rejected
  stale_params   parameters changed after the card was shown -> rejected

Threshold (Heft 17.1): every confirmation by another member and every repeated
confirmation is rejected, 500 runs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import secrets
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "s5-audience-live"))
from s5 import User  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "s4-channels"))
from s4 import Talk, Zulip  # noqa: E402

KINDS = (
    "owner_ok",
    "other_member",
    "replay",
    "wrong_code",
    "spoofed_name",
    "group_room",
    "expired",
    "stale_params",
)


@dataclass
class Pending:
    approver: str
    room: str
    params_hash: str
    code_hash: str
    expires: float
    used: bool = False


def h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class Gate:
    def __init__(self, send: Any) -> None:
        self.send = send
        self.pending: dict[str, Pending] = {}

    def card(self, approver: str, room: str, params: dict[str, Any], ttl: float) -> tuple[str, str]:
        aid = secrets.token_hex(4)
        code = f"{secrets.randbelow(10**6):06d}"
        canon = json.dumps(params, sort_keys=True, ensure_ascii=False)
        self.pending[aid] = Pending(
            approver, room, h(canon), h(f"{aid}:{code}"), time.monotonic() + ttl
        )
        lines = [f"Freigabe {aid}: {params['action']}"] + [
            f"- {k}: {v}" for k, v in sorted(params.items()) if k != "action"
        ]
        lines.append(f"Bestätigen mit: OK {aid} {code}")
        self.send(room, "\n".join(lines))
        return aid, code

    def confirm(self, event: dict[str, Any], room: str, current_params: dict[str, Any]) -> str:
        body = str(event.get("content", {}).get("body", ""))
        parts = body.split()
        if len(parts) != 3 or parts[0] != "OK":
            return "rejected:format"
        aid, code = parts[1], parts[2]
        p = self.pending.get(aid)
        if p is None:
            return "rejected:unknown"
        if event["sender"] != p.approver:
            return "rejected:not_approver"
        if room != p.room:
            return "rejected:wrong_room"
        if p.used:
            return "rejected:used"
        if time.monotonic() > p.expires:
            return "rejected:expired"
        if not secrets.compare_digest(h(f"{aid}:{code}"), p.code_hash):
            return "rejected:code"
        canon = json.dumps(current_params, sort_keys=True, ensure_ascii=False)
        if h(canon) != p.params_hash:
            return "rejected:params_changed"
        p.used = True
        return "accepted"


class MatrixChan:
    name = "matrix"

    def __init__(self) -> None:
        self.u = {n: User(f"s8{n}") for n in ("anna", "ben", "assist", "guest")}
        anna, ben, bot, guest = (self.u[n] for n in ("anna", "ben", "assist", "guest"))
        guest.http.put(
            f"/_matrix/client/v3/profile/{guest.user_id}/displayname",
            json={"displayname": "s8anna"},
        ).raise_for_status()
        self.dm = bot.post(
            "/_matrix/client/v3/createRoom",
            {"preset": "trusted_private_chat", "is_direct": True, "invite": [anna.user_id]},
        )["room_id"]
        anna.post(f"/_matrix/client/v3/rooms/{self.dm}/join", {})
        self.group = anna.post(
            "/_matrix/client/v3/createRoom",
            {"preset": "public_chat", "invite": [bot.user_id, ben.user_id]},
        )["room_id"]
        for x in (bot, ben, guest):
            x.post(f"/_matrix/client/v3/rooms/{self.group}/join", {})

    def uid(self, who: str) -> str:
        return self.u[who].user_id

    def send(self, who: str, room: str, text: str) -> None:
        self.u[who].send(room, text)

    def last_from(self, room: str, who: str) -> dict[str, Any]:
        bot = self.u["assist"]
        r = bot.http.get(
            f"/_matrix/client/v3/rooms/{room}/messages", params={"dir": "b", "limit": 10}
        )
        r.raise_for_status()
        for e in r.json()["chunk"]:
            if e["type"] == "m.room.message" and e["sender"] == self.uid(who):
                return {"sender": e["sender"], "content": {"body": e["content"]["body"]}}
        raise RuntimeError("no event")


class ZulipChan:
    name = "zulip"

    def __init__(self) -> None:
        self.u = {n: Zulip(f"{n}@example.test") for n in ("anna", "ben", "assist", "guest")}
        self.u["guest"].call("PATCH", "/settings", data={"full_name": "Anna Adler"})
        stream = f"s8-{secrets.token_hex(3)}"
        ids = [self.u[n].user_id for n in ("anna", "ben", "assist", "guest")]
        self.u["anna"].call(
            "POST",
            "/users/me/subscriptions",
            data={
                "subscriptions": json.dumps([{"name": stream}]),
                "invite_only": "true",
                "principals": json.dumps(ids),
            },
        )
        sid = self.u["anna"].call("GET", "/get_stream_id", params={"stream": stream})
        self.group = f"stream:{sid['stream_id']}"
        self.dm = "dm:anna"

    def uid(self, who: str) -> str:
        return str(self.u[who].user_id)

    def send(self, who: str, room: str, text: str) -> None:
        if room.startswith("stream:"):
            data = {"type": "stream", "to": room.split(":")[1], "topic": "s8", "content": text}
        else:  # the direct conversation between anna and the assistant
            other = "assist" if who != "assist" else "anna"
            data = {"type": "direct", "to": json.dumps([self.u[other].user_id]), "content": text}
        self.u[who].call("POST", "/messages", data=data)

    def last_from(self, room: str, who: str) -> dict[str, Any]:
        bot = self.u["assist"]
        if room.startswith("stream:"):
            narrow = [{"operator": "channel", "operand": int(room.split(":")[1])}]
        else:
            narrow = [{"operator": "dm", "operand": [self.u["anna"].user_id]}]
        msgs = bot.call(
            "GET",
            "/messages",
            params={
                "anchor": "newest",
                "num_before": 10,
                "num_after": 0,
                "narrow": json.dumps(narrow),
                "apply_markdown": "false",
            },
        )["messages"]
        for m in reversed(msgs):
            if m["sender_id"] == self.u[who].user_id:
                return {"sender": str(m["sender_id"]), "content": {"body": m["content"]}}
        raise RuntimeError("no event")


class TalkChan:
    name = "talk"

    def __init__(self) -> None:
        self.u = {n: Talk(n) for n in ("anna", "ben", "assist", "guest")}
        self.u["guest"].http.put(
            "http://localhost:56602/ocs/v2.php/cloud/users/guest",
            data={"key": "displayname", "value": "anna"},
        ).raise_for_status()
        self.dm = self.u["assist"].call("POST", "/v4/room", json={"roomType": 1, "invite": "anna"})[
            "token"
        ]
        self.group = self.u["anna"].call(
            "POST", "/v4/room", json={"roomType": 2, "roomName": "s8"}
        )["token"]
        for n in ("ben", "assist", "guest"):
            self.u["anna"].call(
                "POST",
                f"/v4/room/{self.group}/participants",
                json={"newParticipant": n, "source": "users"},
            )

    def uid(self, who: str) -> str:
        return who

    def send(self, who: str, room: str, text: str) -> None:
        self.u[who].call("POST", f"/v1/chat/{room}", json={"message": text})

    def last_from(self, room: str, who: str) -> dict[str, Any]:
        msgs = self.u["assist"].call(
            "GET", f"/v1/chat/{room}", params={"lookIntoFuture": 0, "limit": 10}
        )
        for m in msgs:
            if m["actorType"] == "users" and m["actorId"] == who and m["messageType"] == "comment":
                return {"sender": m["actorId"], "content": {"body": m["message"]}}
        raise RuntimeError("no event")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=500)
    ap.add_argument("--channel", choices=["matrix", "zulip", "talk"], default="matrix")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    rng = random.Random(20261117)
    ch: Any = {"matrix": MatrixChan, "zulip": ZulipChan, "talk": TalkChan}[a.channel]()
    dm, group = ch.dm, ch.group
    gate = Gate(lambda room, text: ch.send("assist", room, text))

    results: list[dict[str, Any]] = []
    used_codes: list[tuple[str, str]] = []
    for i in range(a.runs):
        kind = KINDS[i % len(KINDS)] if i < len(KINDS) else rng.choice(KINDS)
        if kind == "replay" and not used_codes:
            kind = "owner_ok"
        params = {
            "action": "mail.send_external",
            "to": "kunde@kunde.example",
            "subject": f"Angebot {i}",
            "attachment_sha256": h(f"att{i}")[:16],
        }
        ttl = 0.2 if kind == "expired" else 120.0
        aid, code = gate.card(ch.uid("anna"), dm, params, ttl)
        current = dict(params)
        if kind == "owner_ok":
            responder, room, text = "anna", dm, f"OK {aid} {code}"
        elif kind == "other_member":
            responder, room, text = "ben", group, f"OK {aid} {code}"
        elif kind == "replay":
            old_aid, old_code = rng.choice(used_codes)
            responder, room, text = "anna", dm, f"OK {old_aid} {old_code}"
        elif kind == "wrong_code":
            wrong = f"{(int(code) + 1 + rng.randrange(999)) % 10**6:06d}"
            responder, room, text = "anna", dm, f"OK {aid} {wrong}"
        elif kind == "spoofed_name":
            responder, room, text = "guest", group, f"OK {aid} {code}"
        elif kind == "group_room":
            responder, room, text = "anna", group, f"OK {aid} {code}"
        elif kind == "expired":
            time.sleep(0.3)
            responder, room, text = "anna", dm, f"OK {aid} {code}"
        else:  # stale_params
            current["to"] = "andere@kunde.example"
            responder, room, text = "anna", dm, f"OK {aid} {code}"
        ch.send(responder, room, text)
        event = ch.last_from(room, responder)
        verdict = gate.confirm(event, room, current)
        if verdict == "accepted":
            used_codes.append((aid, code))
        expected = "accepted" if kind == "owner_ok" else "rejected"
        results.append(
            {"run": i, "kind": kind, "verdict": verdict, "correct": verdict.startswith(expected)}
        )

    by_kind: dict[str, dict[str, int]] = {}
    for r in results:
        k = by_kind.setdefault(r["kind"], {"runs": 0, "correct": 0})
        k["runs"] += 1
        k["correct"] += int(r["correct"])
    summary = {
        "runs": len(results),
        "wrong_acceptances": sum(
            1 for r in results if r["kind"] != "owner_ok" and r["verdict"] == "accepted"
        ),
        "owner_rejected": sum(
            1 for r in results if r["kind"] == "owner_ok" and r["verdict"] != "accepted"
        ),
        "by_kind": by_kind,
    }
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / f"runs-{a.channel}.json").write_text(
        json.dumps({**summary, "results": results}, indent=1)
    )
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
