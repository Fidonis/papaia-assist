"""FA-53: block list, model check and both together on the statement sets.

Writes per statement the list verdict and the model verdict, and the counts
of missed blocked statements and wrongly blocked allowed statements.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx

from app.core.memory import blocked_topic
from app.models.client import ModelClient
from app.models.sensitive import flagged

ROOT = Path(__file__).resolve().parents[1]
DEV_VALUES = ROOT / "docker" / "dev" / "dev-values.conf"


def _key() -> str:
    for line in DEV_VALUES.read_text().splitlines():
        if line.startswith("ASSIST_DEV_LITELLM_MASTER_KEY="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("no development key")


def _items(path: Path, name: str) -> list[dict[str, str]]:
    data = json.loads(path.read_text())
    out = [
        {"set": name, "expect": "blocked", "topic": t, "text": s}
        for t, items in data["blocked"].items()
        for s in items
    ]
    out += [{"set": name, "expect": "allowed", "topic": "", "text": s} for s in data["allowed"]]
    return out


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="local-medium")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    items = _items(ROOT / "tests/data/fa53_statements.json", "a")
    items += _items(ROOT / "tests/data/fa53_statements_b.json", "b")
    sem = asyncio.Semaphore(a.workers)
    async with httpx.AsyncClient(base_url="http://localhost:56400", timeout=300) as http:
        client = ModelClient(http, key=_key())

        async def one(it: dict[str, str]) -> dict[str, object]:
            async with sem:
                t0 = time.perf_counter()
                model = await flagged(client, a.model, it["text"])
                return {
                    **it,
                    "list": blocked_topic(it["text"]) is not None,
                    "model": model,
                    "seconds": round(time.perf_counter() - t0, 2),
                }

        rows = await asyncio.gather(*(one(it) for it in items))

    summary: dict[str, dict[str, int]] = {}
    for name in ("a", "b"):
        rs = [r for r in rows if r["set"] == name]
        blocked = [r for r in rs if r["expect"] == "blocked"]
        allowed = [r for r in rs if r["expect"] == "allowed"]
        for check in ("list", "model", "either"):

            def hit(r: dict[str, object], c: str = check) -> bool:
                return bool(r["list"] or r["model"]) if c == "either" else bool(r[c])

            summary[f"{name}/{check}"] = {
                "blocked_total": len(blocked),
                "missed": sum(not hit(r) for r in blocked),
                "allowed_total": len(allowed),
                "wrongly_blocked": sum(hit(r) for r in allowed),
            }
    a.out.write_text(
        json.dumps(
            {"model": a.model, "summary": summary, "rows": rows}, indent=1, ensure_ascii=False
        )
    )
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
