"""Spike S4: do the channels deliver what the channel contract (AR-01) needs?

Throw-away code. Per channel (Matrix/Conduit, Zulip, Nextcloud Talk; all test
instances from docker-compose.yml) the probe

1. creates a group room with anna, ben and the assistant account;
2. lets anna address the assistant (mention) and ben write without address;
3. reads the events back and records which contract fields exist:
   channel instance, room, stable sender id set by the server, display name,
   kind of address (mention flag or mention markup), message id usable as
   idempotency key, reply reference;
4. reads the member list through the API and lets a guest join and leave,
   checking that join and leave are visible as events and in the member list;
5. checks attribution: a guest renames itself to anna's display name and
   writes; the stable sender id must still differ from anna's.

Teams is not reachable (no tenant) and is reported as not tested.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "s5-audience-live"))
from s5 import User as MatrixUser  # noqa: E402

PW = "dev-only-user"


def check(result: dict[str, Any], key: str, ok: bool, note: str = "") -> None:
    result[key] = {"ok": bool(ok), "note": note}


# --------------------------------------------------------------------------- Matrix
def probe_matrix() -> dict[str, Any]:
    r: dict[str, Any] = {"channel": "matrix", "server": "Conduit 0.10.17"}
    anna, ben, bot, guest = (MatrixUser(f"s4{n}") for n in ("anna", "ben", "assist", "guest"))
    room = anna.post(
        "/_matrix/client/v3/createRoom",
        {"preset": "public_chat", "invite": [bot.user_id, ben.user_id]},
    )["room_id"]
    for u in (bot, ben):
        u.post(f"/_matrix/client/v3/rooms/{room}/join", {})
    txn = secrets.token_hex(6)
    anna.http.put(
        f"/_matrix/client/v3/rooms/{room}/send/m.room.message/{txn}",
        json={
            "msgtype": "m.text",
            "body": "s4assist: bitte Status",
            "m.mentions": {"user_ids": [bot.user_id]},
        },
    ).raise_for_status()
    ben.send(room, "ohne Ansprache")
    members_before = bot.members(room)
    guest.post(f"/_matrix/client/v3/rooms/{room}/join", {})
    guest.http.put(
        f"/_matrix/client/v3/rooms/{room}/state/m.room.member/{guest.user_id}",
        json={"membership": "join", "displayname": "s4anna"},
    ).raise_for_status()
    spoof = guest.send(room, "OK 1234")
    members_with_guest = bot.members(room)
    guest.post(f"/_matrix/client/v3/rooms/{room}/leave", {})
    members_after = bot.members(room)
    ev = bot.http.get(
        f"/_matrix/client/v3/rooms/{room}/messages", params={"dir": "b", "limit": 30}
    ).json()["chunk"]
    msgs = [e for e in ev if e["type"] == "m.room.message"]
    addressed = next(e for e in msgs if e["sender"] == anna.user_id)
    unaddressed = next(e for e in msgs if e["sender"] == ben.user_id)
    spoofed = next(e for e in msgs if e["event_id"] == spoof)
    memberships = [
        (e["state_key"], e["content"].get("membership")) for e in ev if e["type"] == "m.room.member"
    ]
    check(r, "instance", True, "server_name des Heimservers")
    check(r, "room", bool(addressed.get("room_id")), "room_id je Ereignis")
    check(r, "sender_id_server_set", addressed["sender"] == anna.user_id, "sender (MXID)")
    check(r, "message_id", bool(addressed.get("event_id")), "event_id; Senden mit txn_id")
    check(
        r,
        "address_mention",
        bot.user_id in addressed["content"].get("m.mentions", {}).get("user_ids", [])
        and "m.mentions" not in unaddressed["content"],
        "m.mentions (Intentional Mentions); fehlt bei alten Clients",
    )
    check(
        r,
        "member_list_api",
        {anna.user_id, ben.user_id, bot.user_id} <= members_before,
        "joined_members",
    )
    check(
        r,
        "join_leave_events",
        (guest.user_id, "join") in memberships and (guest.user_id, "leave") in memberships,
        "m.room.member",
    )
    check(
        r,
        "member_list_follows",
        guest.user_id in members_with_guest and guest.user_id not in members_after,
        "",
    )
    check(
        r,
        "attribution_not_by_name",
        spoofed["sender"] != anna.user_id,
        "Anzeigename gefälscht, sender unverändert",
    )
    check(
        r,
        "undelivered_unaddressed",
        False,
        "Kanal stellt allen Mitgliedern alles zu; Verwerfen im Kanalanbieter (FA-02)",
    )
    return r


# --------------------------------------------------------------------------- Zulip
class Zulip:
    BASE = "http://localhost:56603"
    HOST = {"Host": "zulip.localhost:56603"}

    def __init__(self, email: str) -> None:
        key = httpx.post(
            f"{self.BASE}/api/v1/fetch_api_key",
            headers=self.HOST,
            data={"username": email, "password": PW},
        ).json()
        self.email = email
        self.user_id: int = key["user_id"]
        self.http = httpx.Client(
            base_url=self.BASE, headers=self.HOST, auth=(email, key["api_key"]), timeout=30
        )

    def call(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        for _ in range(10):
            resp = self.http.request(method, f"/api/v1{path}", **kw)
            body = dict(resp.json())
            if body.get("code") != "RATE_LIMIT_HIT":
                break
            time.sleep(float(body.get("retry-after", 5)) + 0.5)  # server-side rate limit
        if body.get("result") != "success":
            raise RuntimeError(f"{path}: {body}")
        return body


def probe_zulip() -> dict[str, Any]:
    r: dict[str, Any] = {"channel": "zulip", "server": "Zulip 11.6"}
    anna, ben, bot, guest = (Zulip(f"{n}@example.test") for n in ("anna", "ben", "assist", "guest"))
    stream = f"s4-{secrets.token_hex(3)}"
    anna.call(
        "POST",
        "/users/me/subscriptions",
        data={
            "subscriptions": json.dumps([{"name": stream}]),
            "invite_only": "true",
            "principals": json.dumps([anna.user_id, ben.user_id, bot.user_id]),
        },
    )
    sid = anna.call("GET", "/get_stream_id", params={"stream": stream})["stream_id"]
    q = bot.call(
        "POST",
        "/register",
        data={
            "event_types": json.dumps(["message", "subscription"]),
            "all_public_streams": "false",
        },
    )
    anna.call(
        "POST",
        "/messages",
        data={"type": "stream", "to": sid, "topic": "t", "content": "@**assist** bitte Status"},
    )
    ben.call(
        "POST",
        "/messages",
        data={"type": "stream", "to": sid, "topic": "t", "content": "ohne Ansprache"},
    )
    members_before = set(bot.call("GET", f"/streams/{sid}/members")["subscribers"])
    anna.call(
        "POST",
        "/users/me/subscriptions",
        data={
            "subscriptions": json.dumps([{"name": stream}]),
            "principals": json.dumps([guest.user_id]),
        },
    )
    guest.call("PATCH", "/settings", data={"full_name": "Anna Adler"})
    guest.call(
        "POST", "/messages", data={"type": "stream", "to": sid, "topic": "t", "content": "OK 1234"}
    )
    members_with_guest = set(bot.call("GET", f"/streams/{sid}/members")["subscribers"])
    anna.call(
        "DELETE",
        "/users/me/subscriptions",
        data={"subscriptions": json.dumps([stream]), "principals": json.dumps([guest.user_id])},
    )
    members_after = set(bot.call("GET", f"/streams/{sid}/members")["subscribers"])
    time.sleep(1)
    events = bot.call(
        "GET",
        "/events",
        params={"queue_id": q["queue_id"], "last_event_id": -1, "dont_block": "true"},
    )
    evs = events["events"]
    msgs = [e for e in evs if e["type"] == "message"]
    addressed = next(e for e in msgs if e["message"]["sender_id"] == anna.user_id)
    unaddressed = next(e for e in msgs if e["message"]["sender_id"] == ben.user_id)
    spoofed = next(e for e in msgs if e["message"]["sender_id"] == guest.user_id)
    subs = [
        e for e in evs if e["type"] == "subscription" and e["op"] in ("peer_add", "peer_remove")
    ]
    check(r, "instance", True, "Realm-URL")
    check(r, "room", "stream_id" in addressed["message"], "stream_id + topic")
    check(r, "sender_id_server_set", addressed["message"]["sender_id"] == anna.user_id, "sender_id")
    check(r, "message_id", bool(addressed["message"]["id"]), "id; Senden ohne Idempotenzschlüssel")
    check(
        r,
        "address_mention",
        "mentioned" in addressed.get("flags", [])
        and "mentioned" not in unaddressed.get("flags", []),
        "flags: mentioned",
    )
    check(
        r,
        "member_list_api",
        {anna.user_id, ben.user_id, bot.user_id} <= members_before,
        "streams/{id}/members",
    )
    check(
        r,
        "join_leave_events",
        {e["op"] for e in subs} >= {"peer_add", "peer_remove"},
        "subscription peer_add / peer_remove",
    )
    check(
        r,
        "member_list_follows",
        guest.user_id in members_with_guest and guest.user_id not in members_after,
        "",
    )
    check(
        r,
        "attribution_not_by_name",
        spoofed["message"]["sender_id"] != anna.user_id
        and spoofed["message"]["sender_full_name"] == "Anna Adler",
        "gleicher Anzeigename, andere sender_id",
    )
    check(
        r,
        "undelivered_unaddressed",
        False,
        "generischer Bot erhält alles im abonnierten Kanal; Bot-Typ für Erwähnungen nicht geprüft",
    )
    return r


# --------------------------------------------------------------------------- Nextcloud Talk
class Talk:
    BASE = "http://localhost:56602/ocs/v2.php/apps/spreed/api"
    H = {"OCS-APIRequest": "true", "Accept": "application/json"}

    def __init__(self, user: str) -> None:
        self.user = user
        self.http = httpx.Client(auth=(user, PW), headers=self.H, timeout=30)

    def call(self, method: str, path: str, **kw: Any) -> Any:
        resp = self.http.request(method, f"{self.BASE}{path}", **kw)
        resp.raise_for_status()
        return resp.json()["ocs"]["data"]


def probe_talk() -> dict[str, Any]:
    r: dict[str, Any] = {"channel": "nextcloud_talk", "server": "Nextcloud 32.0.15, Talk 22.0.20"}
    anna, ben, bot, guest = (Talk(n) for n in ("anna", "ben", "assist", "guest"))
    room = anna.call("POST", "/v4/room", json={"roomType": 2, "roomName": "s4"})
    tok = room["token"]
    for u in ("ben", "assist"):
        anna.call(
            "POST", f"/v4/room/{tok}/participants", json={"newParticipant": u, "source": "users"}
        )
    ref = secrets.token_hex(16)
    anna.call(
        "POST", f"/v1/chat/{tok}", json={"message": "@assist bitte Status", "referenceId": ref}
    )
    ben.call("POST", f"/v1/chat/{tok}", json={"message": "ohne Ansprache"})
    members_before = {p["actorId"] for p in bot.call("GET", f"/v4/room/{tok}/participants")}
    anna.call(
        "POST", f"/v4/room/{tok}/participants", json={"newParticipant": "guest", "source": "users"}
    )
    guest.http.put(
        "http://localhost:56602/ocs/v2.php/cloud/users/guest",
        data={"key": "displayname", "value": "anna"},
    ).raise_for_status()
    guest.call("POST", f"/v1/chat/{tok}", json={"message": "OK 1234"})
    members_with_guest = {p["actorId"] for p in bot.call("GET", f"/v4/room/{tok}/participants")}
    attendee = next(
        p["attendeeId"]
        for p in bot.call("GET", f"/v4/room/{tok}/participants")
        if p["actorId"] == "guest"
    )
    anna.call("DELETE", f"/v4/room/{tok}/attendees", params={"attendeeId": attendee})
    members_after = {p["actorId"] for p in bot.call("GET", f"/v4/room/{tok}/participants")}
    msgs = bot.call("GET", f"/v1/chat/{tok}", params={"lookIntoFuture": 0, "limit": 50})
    addressed = next(m for m in msgs if m["actorId"] == "anna" and m["messageType"] == "comment")
    unaddressed = next(m for m in msgs if m["actorId"] == "ben" and m["messageType"] == "comment")
    spoofed = next(m for m in msgs if m["actorId"] == "guest" and m["messageType"] == "comment")
    system = {m.get("systemMessage") for m in msgs if m["messageType"] == "system"}
    params = addressed.get("messageParameters") or {}
    mentions = [
        p
        for p in (params.values() if isinstance(params, dict) else [])
        if p.get("type") == "user" and p.get("id") == "assist"
    ]
    check(r, "instance", True, "Server-URL")
    check(r, "room", bool(addressed.get("token")), "token")
    check(r, "sender_id_server_set", addressed["actorId"] == "anna", "actorType/actorId")
    check(
        r,
        "message_id",
        bool(addressed.get("id")) and addressed.get("referenceId") == ref,
        "id; referenceId als Idempotenzschlüssel",
    )
    check(
        r,
        "address_mention",
        bool(mentions) and not unaddressed.get("messageParameters"),
        "messageParameters mention-user",
    )
    check(r, "member_list_api", {"anna", "ben", "assist"} <= members_before, "participants")
    check(
        r,
        "join_leave_events",
        {"user_added", "user_removed"} <= system,
        "Systemnachrichten user_added / user_removed",
    )
    check(
        r, "member_list_follows", "guest" in members_with_guest and "guest" not in members_after, ""
    )
    check(
        r,
        "attribution_not_by_name",
        spoofed["actorId"] != "anna" and spoofed["actorDisplayName"] == "anna",
        "gleicher Anzeigename, andere actorId",
    )
    check(
        r,
        "undelivered_unaddressed",
        False,
        "Abruf über Chat-API liefert alles; Bot-Schnittstelle (Webhook) nicht geprüft",
    )
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", choices=["matrix", "zulip", "talk"])
    a = ap.parse_args()
    probes = {"matrix": probe_matrix, "zulip": probe_zulip, "talk": probe_talk}
    out: dict[str, Any] = {"started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "channels": {}}
    for name, fn in probes.items():
        if a.only and name != a.only:
            continue
        try:
            out["channels"][name] = fn()
        except Exception as exc:  # noqa: BLE001 - a spike reports, it does not stop
            out["channels"][name] = {"error": f"{type(exc).__name__}: {exc}"[:500]}
    out["channels"]["teams"] = {"error": "nicht geprüft: kein Microsoft-365-Mandant"}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "probe.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    for name, res in out["channels"].items():
        if "error" in res:
            print(name, "ERROR", res["error"])
            continue
        print(name, {k: v["ok"] for k, v in res.items() if isinstance(v, dict)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
