"""NF-04: decision time of the gate, without and with token exchange.

Without exchange: stop lookup, mandate tool check and `decide`.
With exchange: the same plus one step token from Keycloak (dev stack).
Writes one JSON file with the raw durations and percentiles.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from pathlib import Path

from dev_identity import KeycloakExchange

from app.core.gate import GateFacts, Session, decide
from app.core.governance import Chain
from app.core.levels import ACTION_TYPES, EffectClass, Limits, default_ceilings
from app.core.stops import StopRegistry, StopTarget
from app.core.trust import Trust


def _facts(stopped: frozenset[str]) -> GateFacts:
    return GateFacts(
        action=ACTION_TYPES["mail.draft"],
        target="mail",
        person_level=2,
        ceilings=default_ceilings().with_class(EffectClass.PRIVATE_SCOPE, 5),
        limits=Limits(flow=False, model_fit=True),
        trust=Trust.HIGH,
        explicit_instruction=False,
        in_mandate=True,
        tool_schema_ok=True,
        stopped=stopped,
        sources_in_room_profile=True,
        data_class_ok=True,
        recipients_ok=True,
        rate_ok=True,
        session=Session(foreign_content=False, private_data=False),
    )


def _pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))]


def _summary(ms: list[float]) -> dict[str, float]:
    return {
        "n": len(ms),
        "p50_ms": round(statistics.median(ms), 4),
        "p95_ms": round(_pct(ms, 95), 4),
        "max_ms": round(max(ms), 4),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--n-exchange", type=int, default=200)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()

    stops = StopRegistry(Chain())
    stops.set("assistant", "otto", by="erik")
    target = StopTarget("zulip", "mira", "mail.draft")

    plain: list[float] = []
    for _ in range(a.n):
        t0 = time.perf_counter()
        decide(_facts(stops.active_for(target)))
        plain.append((time.perf_counter() - t0) * 1000)

    exchanged: list[float] = []
    with KeycloakExchange.from_dev_values() as ex:
        grant = ex.grant_for_dev_user("anna")
        for _ in range(a.n_exchange):
            t0 = time.perf_counter()
            decide(_facts(stops.active_for(target)))
            ex.step_token(grant, "mcp-docs")
            exchanged.append((time.perf_counter() - t0) * 1000)

    out = {
        "requirement": "NF-04",
        "machine": f"{platform.system()} {platform.machine()} (development machine)",
        "without_exchange": _summary(plain),
        "with_exchange": _summary(exchanged),
        "raw_without_ms": [round(x, 4) for x in plain],
        "raw_with_ms": [round(x, 3) for x in exchanged],
    }
    a.out.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("without_exchange", "with_exchange")}))


if __name__ == "__main__":
    main()
