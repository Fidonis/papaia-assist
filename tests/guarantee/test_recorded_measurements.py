"""Limits checked on recorded runs (NF-04).

These tests read the raw output of runs that took place; they do not run the
measurement. Command and location are named in docs/spec/berichte/M1.md.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

RAW = Path(__file__).resolve().parents[2] / "docs" / "m1" / "raw"


@pytest.mark.req("NF-04")
def test_gate_decision_time_within_limits_on_the_recorded_run() -> None:
    data = json.loads((RAW / "nf04-gate.json").read_text())
    assert data["without_exchange"]["n"] >= 1000
    assert data["without_exchange"]["p95_ms"] <= 20
    assert data["with_exchange"]["p95_ms"] <= 300


@pytest.mark.req("NF-06", "FA-73")
def test_stop_effective_within_ten_seconds_on_the_recorded_run() -> None:
    data = json.loads((RAW / "nf06-stops.json").read_text())
    assert data["n"] >= 100
    assert data["max_s"] <= 10


@pytest.mark.req("FA-53")
def test_no_blocked_statement_passes_both_checks_on_the_recorded_run() -> None:
    data = json.loads((RAW / "fa53-local-medium.json").read_text())
    for name in ("a", "b"):
        both = data["summary"][f"{name}/either"]
        assert both["blocked_total"] == 70
        assert both["missed"] == 0


@pytest.mark.req("NF-01")
def test_input_indicator_within_two_seconds_on_the_recorded_matrix_run() -> None:
    data = json.loads((RAW.parent.parent / "m3" / "raw" / "nf01-matrix.json").read_text())
    assert data["n"] == 100  # noqa: PLR2004
    assert data["p95_ms"] <= 2000  # noqa: PLR2004


def _ops() -> dict[str, Any]:
    return dict(json.loads((RAW.parent.parent / "m6" / "raw" / "ops.json").read_text()))


@pytest.mark.req("OP-02")
def test_recorded_profile_run_has_no_way_outside() -> None:
    probes: dict[str, str] = _ops()["op02"]
    for service, probe in probes.items():
        assert "'default_route': False" in probe and "'outside': 'OSError'" in probe, service
    assert "'litellm': True" in probes["assist-reader"]


@pytest.mark.req("NF-09")
def test_recorded_restarts_are_within_sixty_seconds() -> None:
    runs: dict[str, list[float]] = _ops()["nf09_restart_s"]
    assert all(t <= 60 for ts in runs.values() for t in ts)  # noqa: PLR2004


@pytest.mark.req("NF-10")
def test_recorded_idle_need_is_within_class_s() -> None:
    idle: dict[str, dict[str, str]] = _ops()["nf10_idle"]
    mib = sum(float(v["mem"].split("MiB")[0]) for v in idle.values())
    assert mib < 4 * 1024


@pytest.mark.req("NF-09")
def test_recorded_restarts_lose_no_open_event() -> None:
    ev: dict[str, object] = _ops()["nf09_events"]
    assert ev["sent"] == ev["sent_again"] == "[202]"
    assert ev["open_before"] == ev["open_after_restarts"] == ev["open_after_resend"] == 100  # noqa: PLR2004
