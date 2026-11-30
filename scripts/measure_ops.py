"""Operation checks of the profile `assist` on the development machine.

OP-02: the reader has no default route, reaches LiteLLM and nothing outside;
       the other services reach nothing outside either.
NF-10: CPU and memory of the four services without a model, idle and after
       the restarts (no load).
NF-09: time from `docker restart` of a service until it is healthy (3 runs);
       100 events taken by assist-core before its restarts are all still open
       afterwards, and sending them again after the restarts adds none.

The development LiteLLM container joins the reader network for the run and
leaves it afterwards. Nothing outside the machine is contacted: the outward
attempt goes to 192.0.2.1 (TEST-NET-1).

Usage: uv run --locked python scripts/measure_ops.py --out docs/m6/raw/ops.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path
from typing import Any

COMPOSE = ["docker", "compose", "-f", "docker/assist/compose.yaml"]
PROJECT = "papaia-assist-profile"
SERVICES = ("assist-api", "assist-core", "assist-gate", "assist-reader")
LITELLM = "papaia-assist-dev-litellm-1"
READER_NET = f"{PROJECT}_assist-reader"
PROBE = """
import socket, sys
routes = open('/proc/net/route').read().splitlines()[1:]
default = any(r.split()[1] == '00000000' for r in routes)
def reach(host, port):
    try:
        socket.create_connection((host, port), 3).close(); return True
    except OSError as e:
        return type(e).__name__
print(repr({'default_route': default, 'outside': reach('192.0.2.1', 443),
            'litellm': reach('litellm', 4000) if sys.argv[1] == 'reader' else None}))
"""


SEND = """
import base64, hashlib, hmac, json, sys, time, httpx
key = base64.b64decode('ZGV2LW9ubHktaW5sZXQ=')
codes = []
for i in range(100):
    body = json.dumps({'specversion': '1.0', 'id': f'e{i}', 'source': 'dev-flow',
                       'type': 'papaia.conversation.message.v1', 'data': {'text': 'x'}}).encode()
    wid, ts = f'{sys.argv[1]}-{i}', str(int(time.time()))
    sig = base64.b64encode(hmac.new(key, f'{wid}.{ts}.'.encode() + body, hashlib.sha256).digest())
    r = httpx.post('http://assist-core:8080/inlet', content=body, headers={
        'webhook-id': wid, 'webhook-timestamp': ts, 'webhook-signature': 'v1,' + sig.decode()})
    codes.append(r.status_code)
print(sorted(set(codes)))
"""
OPEN = "SELECT count(*) FROM assist.inbox WHERE state = 'open'"


def open_events() -> int:
    return int(
        sh(
            "docker",
            "exec",
            container("assist-db"),
            "psql",
            "-U",
            "assist_owner",
            "-d",
            "assist",
            "-tAc",
            OPEN,
        )
    )


def send(round_: str) -> str:
    return sh("docker", "exec", container("assist-api"), "python", "-c", SEND, round_)


def sh(*cmd: str, check: bool = True) -> str:
    return subprocess.run(cmd, check=check, capture_output=True, text=True).stdout.strip()


def container(service: str) -> str:
    return f"{PROJECT}-{service}-1"


def healthy(service: str, timeout: float = 120) -> float:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        state = sh(
            "docker", "inspect", "-f", "{{.State.Health.Status}}", container(service), check=False
        )
        if state == "healthy":
            return time.monotonic() - t0
        time.sleep(0.2)
    raise TimeoutError(service)


def stats() -> dict[str, Any]:
    out = {}
    for line in sh(
        "docker",
        "stats",
        "--no-stream",
        "--format",
        "{{json .}}",
        *(container(s) for s in (*SERVICES, "assist-db")),
    ).splitlines():
        row = json.loads(line)
        out[row["Name"]] = {"cpu": row["CPUPerc"], "mem": row["MemUsage"]}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    res: dict[str, Any] = {
        "cmd": "measure_ops.py",
        "image": sh("docker", "image", "inspect", "-f", "{{.Id}}", "papaia-assist:dev"),
    }
    sh(*COMPOSE, "up", "-d")
    try:
        sh("docker", "network", "connect", "--alias", "litellm", READER_NET, LITELLM)
        for s in SERVICES:
            healthy(s)
        res["op02"] = {
            s: sh(
                "docker",
                "exec",
                container(s),
                "python",
                "-c",
                PROBE,
                "reader" if s == "assist-reader" else "other",
            )
            for s in SERVICES
        }
        res["nf09_events"] = {"sent": send("first"), "open_before": open_events()}
        time.sleep(5)
        res["nf10_idle"] = stats()
        res["nf09_restart_s"] = {}
        for s in SERVICES:
            runs = []
            for _ in range(3):
                t0 = time.monotonic()
                sh("docker", "restart", container(s))
                healthy(s)
                runs.append(round(time.monotonic() - t0, 2))
            res["nf09_restart_s"][s] = runs
        res["nf09_events"]["open_after_restarts"] = open_events()
        res["nf09_events"]["sent_again"] = send("again")
        res["nf09_events"]["open_after_resend"] = open_events()
        res["nf10_after"] = stats()
    finally:
        sh("docker", "network", "disconnect", READER_NET, LITELLM, check=False)
        sh(*COMPOSE, "down", check=False)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
