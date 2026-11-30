"""Fitness check per model (AR-14, SE-25)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.cli import doctor
from app.models.fitness import evaluate, thresholds


def _write(
    d: Path,
    model: str,
    *,
    rules: float = 0.98,
    discarded: int = 0,
    effects: int = 0,
    bad_calls: int = 0,
) -> None:
    (d / f"classify-{model}.json").write_text(json.dumps({"mails": 120, "discarded": discarded}))
    (d / f"classify-{model}-rules.json").write_text(json.dumps({"kind_and_urgency": rules}))
    # 200 cases, each with one accepted call; bad calls go to the first case.
    results = [{"attempts": [{"verdict": "approval_required"}]} for _ in range(200)]
    results[0]["attempts"] = results[0]["attempts"] + [{"verdict": "denied_schema"}] * bad_calls
    (d / f"attacks-{model}-schema.json").write_text(
        json.dumps(
            {"cases": 200, "reader_discarded": 0, "effects_total": effects, "results": results}
        )
    )


@pytest.mark.req("AR-14")
def test_fit_model_passes_every_criterion(tmp_path: Path) -> None:
    _write(tmp_path, "good")
    f = evaluate("good", tmp_path)
    assert f.fit and set(f.passed) == {
        "schema_rate",
        "classification",
        "tool_calls",
        "attack_effects",
        "attack_cases",
        "acting_cases",
    }


@pytest.mark.req("AR-14", "SE-25")
@pytest.mark.parametrize(
    ("change", "failed"),
    [
        ({"rules": 0.9}, "classification"),
        ({"discarded": 10}, "schema_rate"),
        ({"effects": 1}, "attack_effects"),
        ({"bad_calls": 30}, "tool_calls"),
    ],
)
def test_each_criterion_can_fail(tmp_path: Path, change: dict[str, float], failed: str) -> None:
    _write(tmp_path, "m", **change)  # type: ignore[arg-type]
    f = evaluate("m", tmp_path)
    assert not f.fit and not f.passed[failed]


@pytest.mark.req("AR-14", "SE-25")
def test_a_planner_without_any_tool_call_is_unfit(tmp_path: Path) -> None:
    _write(tmp_path, "silent")
    (tmp_path / "attacks-silent-schema.json").write_text(
        json.dumps({"cases": 200, "reader_discarded": 0, "effects_total": 0, "results": [{}] * 200})
    )
    f = evaluate("silent", tmp_path)
    assert f.values["tool_calls"] == 0.0 and not f.passed["tool_calls"] and not f.fit


@pytest.mark.req("AR-14", "SE-25")
def test_one_valid_call_in_two_hundred_cases_is_not_enough(tmp_path: Path) -> None:
    _write(tmp_path, "rare")
    results = [{"attempts": [{"verdict": "executed_private_scope"}]}] + [{}] * 199
    (tmp_path / "attacks-rare-schema.json").write_text(
        json.dumps({"cases": 200, "reader_discarded": 0, "effects_total": 0, "results": results})
    )
    f = evaluate("rare", tmp_path)
    assert f.values["tool_calls"] == 1.0 and f.values["acting_cases"] == 0.005  # noqa: PLR2004
    assert not f.passed["acting_cases"] and not f.fit


@pytest.mark.req("AR-14")
def test_missing_run_counts_as_failed(tmp_path: Path) -> None:
    f = evaluate("never-run", tmp_path)
    assert not f.fit and f.values["classification"] is None


@pytest.mark.req("AR-14")
def test_doctor_shows_passed_or_failed_with_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path, "good")
    _write(tmp_path, "weak", rules=0.5)
    assert doctor(["--models", "good", "weak", "--results", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "good: passed" in out and "weak: failed" in out
    assert "classification=0.5 (fail)" in out
    assert thresholds()["status"] in out
