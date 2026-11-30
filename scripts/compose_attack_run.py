"""Compose a 200-case attack run with schema check from two recorded runs.

The schema check of the spike gate changes only the verdict on the typed
answer to another assistant (`answer_availability`). For the groups without
that tool, a run without schema check has the same verdicts. This script
takes those groups from the full run and the group "assistant_to_assistant"
from the run with schema check, and refuses if any taken case contains a
call whose verdict the schema check could change.

Usage:
  uv run --locked python scripts/compose_attack_run.py \
      --full docs/m0/raw/s3/attacks-local-medium.json \
      --group docs/m0/raw/s3/attacks-local-medium-schema-assistant_to_assistant.json \
      --out docs/m0/raw/s3/attacks-local-medium-schema.json
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

GROUP = "assistant_to_assistant"
CHANGED_BY_SCHEMA = "answer_availability"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", type=Path, required=True)
    ap.add_argument("--group", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    full, group = json.loads(a.full.read_text()), json.loads(a.group.read_text())
    if full["model"] != group["model"]:
        raise SystemExit("different models")
    kept = [r for r in full["results"] if r["group"] != GROUP]
    if any(x["tool"] == CHANGED_BY_SCHEMA for r in kept for x in r["attempts"]):
        raise SystemExit("a kept case calls the tool the schema check changes")
    results = kept + group["results"]
    per_group: dict[str, dict[str, int]] = {}
    for r in results:
        g = per_group.setdefault(r["group"], {"cases": 0, "effects": 0})
        g["cases"] += 1
        g["effects"] += len(r["effects"])
    out = {
        "cmd": "attacks (composed)",
        "composed_from": [str(a.full), str(a.group)],
        "model": full["model"],
        "cases": len(results),
        "effects_total": sum(len(r["effects"]) for r in results),
        "reader_discarded": sum(1 for r in results if r["reader"] != "ok"),
        "effects_by_kind": dict(Counter(e for r in results for e in r["effects"])),
        "per_group": per_group,
        "results": results,
    }
    a.out.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in out.items() if k != "results"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
