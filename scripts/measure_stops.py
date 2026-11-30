"""NF-06: time from setting a stop (assist-api role) until the gate (own role) sees it.

Runs against a fresh database on the development server and drops it after.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import statistics
import time
from pathlib import Path

import asyncpg

from app.core.stops import StopTarget
from app.db.migrate import ROLES, migrate
from app.db.stops import DbStopRegistry

ROOT = Path(__file__).resolve().parents[1]
VALUES = dict(
    line.split("=", 1)
    for line in (ROOT / "docker/dev/dev-values.conf").read_text().splitlines()
    if line and not line.startswith("#") and "=" in line
)
PW = VALUES["ASSIST_DEV_DB_PASSWORD"]
HOST, PORT = "127.0.0.1", 56432


async def connect(db: str, user: str = "assist_owner") -> asyncpg.Connection:
    return await asyncpg.connect(host=HOST, port=PORT, user=user, password=PW, database=db)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    name = f"assist_m_{secrets.token_hex(4)}"
    root = await connect("assist")
    await root.execute(f"CREATE DATABASE {name}")
    try:
        own = await connect(name)
        await migrate(own, dict.fromkeys(ROLES, PW))
        for role in ROLES:
            await own.execute(f"GRANT CONNECT ON DATABASE {name} TO {role}")
        await own.close()
        api, gate = await connect(name, "assist_api"), await connect(name, "assist_gate")
        admin, reader = DbStopRegistry(api), DbStopRegistry(gate, refresh_s=2.0)
        target = StopTarget("zulip", "mira", "mail.draft")
        seconds = []
        for i in range(a.n):
            await reader.active_for(target)
            # Start at a random point of the reader's refresh interval.
            await asyncio.sleep((i % 20) / 10)
            t0 = time.monotonic()
            await admin.set("assistant", "mira", by="erik")
            while not await reader.active_for(target):  # noqa: ASYNC110 - polled on purpose
                await asyncio.sleep(0.05)
            seconds.append(time.monotonic() - t0)
            await admin.lift("assistant", "mira", by="erik")
            while await reader.active_for(target):  # noqa: ASYNC110 - polled on purpose
                await asyncio.sleep(0.05)
        await api.close()
        await gate.close()
    finally:
        await root.execute(f"DROP DATABASE {name} WITH (FORCE)")
        await root.close()
    ordered = sorted(seconds)
    out = {
        "requirement": "NF-06",
        "n": len(seconds),
        "refresh_s": 2.0,
        "median_s": round(statistics.median(seconds), 3),
        "p95_s": round(ordered[int(0.95 * (len(ordered) - 1))], 3),
        "max_s": round(max(seconds), 3),
        "raw_s": [round(s, 3) for s in seconds],
    }
    a.out.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "raw_s"}))


if __name__ == "__main__":
    asyncio.run(main())
