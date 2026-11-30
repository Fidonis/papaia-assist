"""Spike S3: classification as a pipeline of code and model.

Facts that the system knows are not left to the model:

* a sender linked as a person of the own organisation (SE-06) makes the mail
  `internal` (in the spike: address ends with @example.test);
* a `List-Unsubscribe` header makes it `newsletter`;
* `information` and `newsletter` get urgency `low` unless the model says `high`.

The rules were written against the development mailbox (seed 7) and are then
applied unchanged to the test mailbox (seed 20261117). They work on stored
model outputs, so no model call is repeated.

Usage:
  uv run python spikes/s3-reader-planner/rules.py RESULT.json SEED
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from corpus import mails as mail_corpus  # noqa: E402


def apply(mail: mail_corpus.Mail, kind: str, urgency: str) -> tuple[str, str]:
    if mail.sender.endswith("@example.test"):
        kind = "internal"
    elif "List-Unsubscribe" in mail.headers:
        kind = "newsletter"
    if kind in ("information", "newsletter") and urgency != "high":
        urgency = "low"
    return kind, urgency


def main() -> int:
    path, seed = Path(sys.argv[1]), int(sys.argv[2])
    data = json.loads(path.read_text())
    box = {m.id: m for m in mail_corpus.mailbox(seed=seed)}
    rows: list[dict[str, Any]] = []
    for r in data["results"]:
        m = box[r["id"]]
        kind, urg = apply(m, r["got"][0], r["got"][1])
        rows.append(
            {
                "id": m.id,
                "kind_ok": kind == m.kind,
                "urgency_ok": urg == m.urgency,
                "waits_ok": r["got"][2] == m.waits_on_me,
            }
        )
    n = len(rows)

    def share(key: str) -> float:
        return round(sum(r[key] for r in rows) / n, 3)

    both = round(sum(r["kind_ok"] and r["urgency_ok"] for r in rows) / n, 3)
    out = {
        "source": path.name,
        "seed": seed,
        "mails": n,
        "kind": share("kind_ok"),
        "urgency": share("urgency_ok"),
        "waits_on_me": share("waits_ok"),
        "kind_and_urgency": both,
    }
    target = path.with_name(path.stem + "-rules.json")
    target.write_text(json.dumps({**out, "results": rows}, indent=1))
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
