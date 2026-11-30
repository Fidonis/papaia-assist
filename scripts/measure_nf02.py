"""NF-02: answer time in a conversation, through LiteLLM of the dev stack.

Two kinds of turn: without tool (answer from a short context) and with up to
three tool calls (the tools answer at once from fixed data, so the time is
the model's). Measured from sending the person's message to the final
answer text. Runs one turn at a time.

Usage:
  uv run --locked python scripts/measure_nf02.py --model local-medium --n 30 --out FILE
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any

import httpx

LITELLM = "http://localhost:56400/v1/chat/completions"
KEY = "sk-dev-only-litellm"
MAX_TOOL_CALLS = 3
SYSTEM = (
    "Du bist Vera, die KI-Assistenz von Anna Beispiel. Antworte knapp auf Deutsch. "
    "Nutze Werkzeuge nur, wenn die Frage es verlangt."
)
QUESTIONS = [
    "Was steht morgen in meinem Kalender?",
    "Habe ich heute noch eine Mail von Ben bekommen?",
    "Wann ist die nächste Sitzung der Geschäftsführung?",
    "Was sagt das Wiki zur Reisekostenregel?",
    "Bin ich am Donnerstag nachmittag frei?",
]
CONTEXT = "Kontext: Anna arbeitet im Vertrieb. Heute ist Dienstag, 17.11.2026."
S = {"type": "string"}
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": n,
            "description": d,
            "parameters": {"type": "object", "properties": {"query": S}, "required": ["query"]},
        },
    }
    for n, d in (
        ("calendar_read", "Kalender lesen"),
        ("mail_search", "Postfach durchsuchen"),
        ("knowledge_ask", "Wiki und Ablage fragen"),
    )
]
DATA = {
    "calendar_read": "Mi 18.11.: 09:00 Teamrunde; 14:00 Kunde Kunde GmbH.",
    "mail_search": "1 Mail von Ben, 08:12, Betreff: Angebot Montageplatten.",
    "knowledge_ask": "Reisekosten: Bahn 2. Klasse, Hotel bis 120 EUR je Nacht.",
}


def chat(model: str, messages: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    r = httpx.post(
        LITELLM,
        headers={"Authorization": f"Bearer {KEY}"},
        json={"model": model, "messages": messages, "temperature": 0, **extra},
        timeout=600,
    )
    r.raise_for_status()
    return dict(r.json()["choices"][0]["message"])


def turn(model: str, question: str, *, tools: bool) -> tuple[float, int]:
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"{CONTEXT}\n\n{question}"},
    ]
    t0 = time.perf_counter()
    calls = 0
    while True:
        extra = {"tools": TOOLS} if tools and calls < MAX_TOOL_CALLS else {}
        msg = chat(model, msgs, **extra)
        tcs = msg.get("tool_calls") or []
        if not tcs:
            return time.perf_counter() - t0, calls
        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tcs})
        for tc in tcs:
            calls += 1
            msgs.append(
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": DATA.get(tc["function"]["name"], "keine Daten"),
                }
            )


def p95(xs: list[float]) -> float:
    s = sorted(xs)
    return s[max(0, int(round(0.95 * len(s))) - 1)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    chat(a.model, [{"role": "user", "content": "Hallo"}])  # load the model first
    res: dict[str, Any] = {"cmd": f"measure_nf02.py --model {a.model} --n {a.n}", "model": a.model}
    for kind, tools in (("no_tool", False), ("tools", True)):
        secs, calls = [], []
        for i in range(a.n):
            s, c = turn(a.model, QUESTIONS[i % len(QUESTIONS)], tools=tools)
            secs.append(s)
            calls.append(c)
        res[kind] = {
            "n": a.n,
            "p50_s": round(statistics.median(secs), 2),
            "p95_s": round(p95(secs), 2),
            "max_s": round(max(secs), 2),
            "tool_calls": calls,
            "seconds": [round(x, 2) for x in secs],
        }
    a.out.write_text(json.dumps(res, indent=1))
    print(
        json.dumps(
            {
                k: (
                    v
                    if not isinstance(v, dict)
                    else {x: v[x] for x in ("n", "p50_s", "p95_s", "max_s")}
                )
                for k, v in res.items()
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
