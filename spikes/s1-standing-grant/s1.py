"""Spike S1: does the standing grant carry? (throw-away code, never shipped)

Stands in for the gate. A synthetic person grants a standing grant (offline
session at client ``assist-gate``; the password grant stands in for the code
flow of a signed-in session). The gate keeps only the sealed offline token and,
while the person is absent, refreshes and exchanges per step for exactly one
target (Standard Token Exchange V2).

Subcommands (all output JSON to --out):

  runs N      N runs: refresh + exchange to a random target, verify each token
              (signature, issuer, single audience, lifetime <= 300 s, azp, sub)
  absent      log the person's online sessions out, keep the offline session,
              then refresh + exchange
  revoke      measure how long tokens keep working after revocation, for
              three ways of revoking (token revocation, consent removal,
              offline-session removal)
  negative    two audiences, unknown audience, exchange by a foreign client,
              target denial for a person without the role (T-01)
  imap        sealed IMAP credential in a store, login to the mail stand-in

Usage: uv run python spikes/s1-standing-grant/s1.py <cmd> [...] --out DIR
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import random
import statistics
import sys
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BASE = "http://localhost:56080"
REALM = f"{BASE}/realms/papaia"
TOKEN = f"{REALM}/protocol/openid-connect/token"
REVOKE = f"{REALM}/protocol/openid-connect/revoke"
GATE = ("assist-gate", "dev-only-gate")
WEB = ("assist-web", "dev-only-web")
PASSWORD = "dev-only-user"
TARGETS = ("mcp-wiki", "mcp-docs", "mcp-knowledge-map")
PERSONS = ("anna", "ben", "cem", "dora", "erik")
EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
ACCESS = "urn:ietf:params:oauth:token-type:access_token"

jwks = jwt.PyJWKClient(f"{REALM}/protocol/openid-connect/certs")


def grant(username: str) -> str:
    r = httpx.post(
        TOKEN,
        auth=GATE,
        data={
            "grant_type": "password",
            "username": username,
            "password": PASSWORD,
            "scope": "openid offline_access aud-assist-gate",
        },
    )
    r.raise_for_status()
    return str(r.json()["refresh_token"])


def refresh(offline: str) -> httpx.Response:
    return httpx.post(
        TOKEN,
        auth=GATE,
        data={"grant_type": "refresh_token", "refresh_token": offline, "scope": "aud-assist-gate"},
    )


def exchange(
    subject: str, target: str | list[str], client: tuple[str, str] = GATE
) -> httpx.Response:
    data: list[tuple[str, str]] = [
        ("grant_type", EXCHANGE),
        ("subject_token", subject),
        ("subject_token_type", ACCESS),
        ("requested_token_type", ACCESS),
    ]
    targets = [target] if isinstance(target, str) else target
    data += [("audience", t) for t in targets]
    data += [("scope", " ".join(f"aud-{t}" for t in targets))]
    return httpx.post(
        TOKEN,
        auth=client,
        content=urllib.parse.urlencode(data),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )


def verify(token: str, target: str) -> dict[str, Any]:
    """What a target does: signature, issuer, expiry and aud == own name."""
    key = jwks.get_signing_key_from_jwt(token)
    claims: dict[str, Any] = jwt.decode(
        token, key.key, algorithms=["RS256"], audience=target, issuer=REALM
    )
    return claims


@dataclass
class Check:
    ok: bool
    reason: str


def check_step_token(claims: dict[str, Any], target: str, sub: str) -> Check:
    aud = claims.get("aud")
    if not (aud == target or aud == [target]):
        return Check(False, f"aud={aud}")
    life = int(claims["exp"]) - int(claims["iat"])
    if life > 300:
        return Check(False, f"lifetime={life}")
    if claims.get("azp") != "assist-gate":
        return Check(False, f"azp={claims.get('azp')}")
    if claims.get("sub") != sub:
        return Check(False, "sub differs")
    return Check(True, "ok")


def sub_of(username: str) -> str:
    r = httpx.post(
        TOKEN,
        auth=WEB,
        data={"grant_type": "password", "username": username, "password": PASSWORD},
    )
    r.raise_for_status()
    return str(jwt.decode(r.json()["access_token"], options={"verify_signature": False})["sub"])


def cmd_runs(n: int, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    offline = {p: grant(p) for p in PERSONS}
    subs = {p: sub_of(p) for p in PERSONS}
    failures: list[dict[str, Any]] = []
    lifetimes: list[int] = []
    auds: dict[str, int] = {}
    durations: list[float] = []
    for i in range(n):
        person, target = rng.choice(PERSONS), rng.choice(TARGETS)
        t0 = time.perf_counter()
        r = refresh(offline[person])
        if r.status_code != 200:
            failures.append({"run": i, "step": "refresh", "status": r.status_code})
            continue
        # A refresh may rotate the offline token; the gate keeps the newest.
        offline[person] = r.json().get("refresh_token", offline[person])
        x = exchange(r.json()["access_token"], target)
        durations.append((time.perf_counter() - t0) * 1000)
        if x.status_code != 200:
            failures.append({"run": i, "step": "exchange", "status": x.status_code})
            continue
        claims = verify(x.json()["access_token"], target)
        lifetimes.append(int(claims["exp"]) - int(claims["iat"]))
        aud = json.dumps(claims.get("aud"))
        auds[aud] = auds.get(aud, 0) + 1
        c = check_step_token(claims, target, subs[person])
        if not c.ok:
            failures.append({"run": i, "step": "check", "reason": c.reason})
    durations.sort()
    return {
        "runs": n,
        "seed": seed,
        "failures": failures,
        "max_lifetime_s": max(lifetimes),
        "audiences": auds,
        "tokens_with_more_than_one_audience": sum(
            v for k, v in auds.items() if k.startswith("[") and k.count(",") > 0
        ),
        "refresh_plus_exchange_ms": {
            "p50": round(statistics.median(durations), 1),
            "p95": round(durations[int(0.95 * len(durations)) - 1], 1),
            "max": round(durations[-1], 1),
        },
    }


class AdminApi:
    def __init__(self) -> None:
        r = httpx.post(
            f"{BASE}/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": "admin",
                "password": "dev-only-kc-admin",
            },
        )
        r.raise_for_status()
        self.http = httpx.Client(
            base_url=f"{BASE}/admin/realms/papaia",
            headers={"Authorization": f"Bearer {r.json()['access_token']}"},
        )

    def uid(self, username: str) -> str:
        return str(self.http.get(f"/users?username={username}&exact=true").json()[0]["id"])

    def gate_uuid(self) -> str:
        return str(self.http.get("/clients?clientId=assist-gate").json()[0]["id"])


def cmd_absent() -> dict[str, Any]:
    admin = AdminApi()
    person = "cem"
    offline = grant(person)
    # An online session as the person would have it in the web workspace.
    httpx.post(
        TOKEN, auth=WEB, data={"grant_type": "password", "username": person, "password": PASSWORD}
    ).raise_for_status()
    uid = admin.uid(person)
    online = admin.http.get(f"/users/{uid}/sessions").json()
    for s in online:
        admin.http.delete(f"/sessions/{s['id']}")
    left_online = admin.http.get(f"/users/{uid}/sessions").json()
    left_offline = admin.http.get(f"/users/{uid}/offline-sessions/{admin.gate_uuid()}").json()
    r = refresh(offline)
    x = exchange(r.json()["access_token"], "mcp-docs") if r.status_code == 200 else None
    return {
        "online_sessions_before": len(online),
        "online_sessions_after": len(left_online),
        "offline_sessions_after": len(left_offline),
        "refresh_status": r.status_code,
        "exchange_status": x.status_code if x is not None else None,
    }


def _probe_after(
    revoke: Callable[[], None], subject: str, step_token: str, offline: str, horizon: float
) -> dict[str, Any]:
    """Revoke, then probe once per second until every path fails or horizon ends."""
    revoke()
    t0 = time.monotonic()
    first_fail: dict[str, float | None] = {"refresh": None, "exchange_old_subject": None}
    step_valid_until: float | None = None
    exp = int(jwt.decode(step_token, options={"verify_signature": False})["exp"])
    while time.monotonic() - t0 < horizon:
        now = time.monotonic() - t0
        if first_fail["refresh"] is None and refresh(offline).status_code != 200:
            first_fail["refresh"] = round(now, 2)
        if (
            first_fail["exchange_old_subject"] is None
            and exchange(subject, "mcp-wiki").status_code != 200
        ):
            first_fail["exchange_old_subject"] = round(now, 2)
        try:
            verify(step_token, "mcp-wiki")
            step_valid_until = round(now, 2)
        except jwt.PyJWTError:
            pass
        if all(v is not None for v in first_fail.values()) and time.time() > exp:
            break
        time.sleep(1)
    return {
        **first_fail,
        "issued_step_token_last_valid_s": step_valid_until,
        "issued_step_token_remaining_at_revoke_s": max(
            0, exp - int(time.time() - (time.monotonic() - t0))
        ),
    }


def cmd_revoke() -> dict[str, Any]:
    out: dict[str, Any] = {}

    def setup(person: str) -> tuple[str, str, str]:
        offline = grant(person)
        r = refresh(offline)
        subject = r.json()["access_token"]
        offline = r.json().get("refresh_token", offline)
        step = exchange(subject, "mcp-wiki").json()["access_token"]
        return offline, subject, step

    # (a) the gate revokes the offline token (person revokes on the transparency page)
    offline, subject, step = setup("anna")
    out["token_revocation"] = _probe_after(
        lambda: httpx.post(
            REVOKE, auth=GATE, data={"token": offline, "token_type_hint": "refresh_token"}
        ).raise_for_status(),
        subject,
        step,
        offline,
        320,
    )
    # (b) consent removed in the account of the person
    offline, subject, step = setup("ben")
    admin = AdminApi()  # admin tokens live 60 s; one per measurement
    uid = admin.uid("ben")
    out["consent_removal"] = _probe_after(
        lambda: admin.http.delete(f"/users/{uid}/consents/assist-gate").raise_for_status(),
        subject,
        step,
        offline,
        320,
    )
    # (c) the offline session is removed by id (administrative stop of one grant)
    offline, subject, step = setup("dora")
    admin = AdminApi()
    uid = admin.uid("dora")
    sessions = admin.http.get(f"/users/{uid}/offline-sessions/{admin.gate_uuid()}").json()

    def drop() -> None:
        for s in sessions:
            admin.http.delete(f"/sessions/{s['id']}?isOffline=true").raise_for_status()

    out["offline_session_removal"] = _probe_after(drop, subject, step, offline, 320)
    return out


def cmd_negative() -> dict[str, Any]:
    offline = grant("ben")
    subject = refresh(offline).json()["access_token"]
    two = exchange(subject, ["mcp-wiki", "mcp-docs"])
    two_aud = None
    if two.status_code == 200:
        two_aud = jwt.decode(two.json()["access_token"], options={"verify_signature": False})["aud"]
    unknown = exchange(subject, "not-a-client")
    foreign = exchange(subject, "mcp-wiki", client=WEB)
    # T-01: the target decides by the person's roles. ben lacks "finance".
    step = exchange(subject, "mcp-docs").json()["access_token"]
    claims = verify(step, "mcp-docs")
    target_denies = "finance" not in claims.get("roles", [])
    wrong_target = True
    try:
        verify(step, "mcp-wiki")
        wrong_target = False
    except jwt.InvalidAudienceError:
        pass
    return {
        "two_audiences": {"status": two.status_code, "aud": two_aud},
        "unknown_audience_status": unknown.status_code,
        "foreign_client_exchange_status": foreign.status_code,
        "target_denies_without_role": target_denies,
        "token_rejected_by_other_target": wrong_target,
    }


def cmd_imap() -> dict[str, Any]:
    import imaplib

    # Store: data key per grant, wrapped by a master key held outside the
    # database (here: in memory of the spike process).
    master = AESGCM(AESGCM.generate_key(bit_length=256))
    data_key = AESGCM.generate_key(bit_length=256)
    nonce_k, nonce_v = os.urandom(12), os.urandom(12)
    wrapped = master.encrypt(nonce_k, data_key, b"grant:anna:imap")
    sealed = AESGCM(data_key).encrypt(nonce_v, b"dev-only-mail", b"grant:anna:imap:password")
    row = {
        "wrapped_key": base64.b64encode(nonce_k + wrapped).decode(),
        "value": base64.b64encode(nonce_v + sealed).decode(),
    }
    dump_has_plain = "dev-only-mail" in json.dumps(row)
    raw_k = base64.b64decode(row["wrapped_key"])
    dk = master.decrypt(raw_k[:12], raw_k[12:], b"grant:anna:imap")
    raw_v = base64.b64decode(row["value"])
    secret = AESGCM(dk).decrypt(raw_v[:12], raw_v[12:], b"grant:anna:imap:password").decode()
    imap = imaplib.IMAP4("127.0.0.1", 56143)
    status, _ = imap.login("anna@example.test", secret)
    folders = len(imap.list()[1] or [])
    imap.logout()
    wrong_aad = False
    try:
        AESGCM(dk).decrypt(raw_v[:12], raw_v[12:], b"grant:ben:imap:password")
    except Exception:  # noqa: BLE001 - any failure counts as rejected
        wrong_aad = True
    return {
        "login": status,
        "folders": folders,
        "dump_contains_plaintext": dump_has_plain,
        "other_grant_cannot_open": wrong_aad,
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["runs", "absent", "revoke", "negative", "imap"])
    p.add_argument("n", nargs="?", type=int, default=1000)
    p.add_argument("--seed", type=int, default=20261117)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    fn: dict[str, Callable[[], dict[str, Any]]] = {
        "runs": lambda: cmd_runs(a.n, a.seed),
        "absent": cmd_absent,
        "revoke": cmd_revoke,
        "negative": cmd_negative,
        "imap": cmd_imap,
    }
    started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    result = {"cmd": a.cmd, "started": started, **fn[a.cmd]()}
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / f"{a.cmd}.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
