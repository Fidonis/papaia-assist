"""NF-01: time from a person's message to the visible input indicator (Matrix).

Runs against the Matrix test server of spike S4. Per run a person writes an
addressed message; the provider long-polls, recognises the address in code
and sets the input indicator. Measured from the end of the person's send to
the end of the indicator request.

Usage:
  PYTHONPATH=src:tests uv run --locked python scripts/measure_nf01.py --n 100 --out FILE
"""

from __future__ import annotations

import argparse
import json
import secrets
import statistics
import threading
import time
from pathlib import Path

from contract.test_matrix_live import account

from app.channels.addressing import Addressing
from app.channels.matrix import MatrixProvider


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    tag = secrets.token_hex(3)
    anna_id, anna = account(f"nf{tag}anna")
    bot_id, bot = account(f"nf{tag}assist")
    room = anna.post(
        "/_matrix/client/v3/createRoom", json={"preset": "private_chat", "invite": [bot_id]}
    ).json()["room_id"]
    bot.post(f"/_matrix/client/v3/rooms/{room}/join", json={}).raise_for_status()
    p = MatrixProvider(bot, instance="matrix-test", own_id=bot_id)
    addressing = Addressing(own_id=bot_id, names=("Vera",))
    since, _ = p.wait(None, timeout_ms=0)
    samples = []
    for i in range(a.n):
        sent_at: list[float] = []

        def write(i: int = i, sent_at: list[float] = sent_at) -> None:
            time.sleep(0.2)
            anna.put(
                f"/_matrix/client/v3/rooms/{room}/send/m.room.message/{secrets.token_hex(6)}",
                json={"msgtype": "m.text", "body": f"Vera, Frage {i}"},
            ).raise_for_status()
            sent_at.append(time.perf_counter())

        t = threading.Thread(target=write)
        t.start()
        done = False
        while not done:
            since, events = p.wait(since)
            for e in events:
                if e.kind == "message" and addressing.addressed(e):
                    p.typing(e.room)
                    done = True
        end = time.perf_counter()
        t.join()
        samples.append((end - sent_at[0]) * 1000)
    samples.sort()
    out = {
        "cmd": f"measure_nf01.py --n {a.n}",
        "server": "Conduit 0.10.17 (S4)",
        "n": len(samples),
        "p50_ms": round(statistics.median(samples), 1),
        "p95_ms": round(samples[int(0.95 * len(samples)) - 1], 1),
        "max_ms": round(samples[-1], 1),
    }
    a.out.write_text(json.dumps({**out, "samples_ms": [round(s, 1) for s in samples]}, indent=1))
    print(json.dumps(out))
    anna.close()
    bot.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
