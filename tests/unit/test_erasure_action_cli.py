"""The reserved module actions as the core runs them (ADR 0048, PLT-66, ASS-41).

`papaia-ctl restore` and `rollback` run each action with `docker compose run` and
the service and arguments the manifest names; the trigger comes in
`PAPAIA_ERASURE_TRIGGER`, not as an argument.
"""

from __future__ import annotations

import sys

import pytest

from app.services import main as entry


@pytest.fixture
def replayed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    def fake(trigger: str) -> dict[str, int]:
        seen.append(trigger)
        return {"applied": 0}

    monkeypatch.setattr(entry, "erasure_replay_from_env", fake)
    return seen


@pytest.mark.req("OP-05")
@pytest.mark.parametrize("trigger", ["restore", "rollback"])
def test_the_replay_takes_the_trigger_the_core_names(
    monkeypatch: pytest.MonkeyPatch, replayed: list[str], trigger: str
) -> None:
    monkeypatch.setattr(sys, "argv", ["main", "assist-erasure-replay"])
    monkeypatch.setenv("PAPAIA_ERASURE_TRIGGER", trigger)
    assert entry.main() == 0
    assert replayed == [trigger]


@pytest.mark.req("OP-05")
def test_an_argument_still_names_the_trigger(
    monkeypatch: pytest.MonkeyPatch, replayed: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["main", "assist-erasure-replay", "recover-snapshot"])
    monkeypatch.delenv("PAPAIA_ERASURE_TRIGGER", raising=False)
    assert entry.main() == 0
    assert replayed == ["recover-snapshot"]


@pytest.mark.req("OP-05")
@pytest.mark.parametrize("value", ["", "upgrade", "restore\n", "x" * 600])
def test_a_missing_or_unknown_trigger_stops_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch, replayed: list[str], value: str
) -> None:
    monkeypatch.setattr(sys, "argv", ["main", "assist-erasure-replay"])
    if value:
        monkeypatch.setenv("PAPAIA_ERASURE_TRIGGER", value)
    else:
        monkeypatch.delenv("PAPAIA_ERASURE_TRIGGER", raising=False)
    with pytest.raises(SystemExit) as stop:
        entry.main()
    assert stop.value.code not in (0, None)
    assert replayed == []
