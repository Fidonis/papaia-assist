"""The utterance sets of the reference-model runs, checked without a model (ASS-13-A3, ASS-05-A3).

Set E holds 30 reminder wishes and 10 utterances without one, set G 30 wishes
to remember and 20 without one, each in German and English. The expected
moment of every reminder wish is the one the code's time reader gives for its
expression at the fixed test clock, so the run compares with the code, never
with a guess.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml

from app.core.when import resolve

SETS = Path(__file__).resolve().parents[1] / "acceptance" / "model"


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((SETS / f"{name}.yaml").read_text(encoding="utf-8"))
    return data


@pytest.mark.req("FA-61", "FA-24")
def test_set_e_has_its_counts_and_every_moment_is_the_time_readers() -> None:
    e = load("reminders")
    zone = ZoneInfo(e["zone"])
    now = datetime.fromisoformat(e["clock"])
    assert len(e["wishes"]) == 30 and len(e["none"]) == 10
    assert {w["lang"] for w in e["wishes"]} == {"de", "en"}
    assert sum(1 for w in e["wishes"] if w.get("before")) >= 5
    for w in e["wishes"]:
        moment = resolve(w["when"], now=now, zone=zone)
        assert moment is not None, w["say"]
        assert f"{moment.astimezone(zone):%Y-%m-%d %H:%M}" == w["at"], w["say"]
        assert w["keywords"] and all(k == k.casefold() for k in w["keywords"])


@pytest.mark.req("FA-51")
def test_set_g_has_its_counts_and_back_references() -> None:
    g = load("remember")
    assert len(g["wishes"]) == 30 and len(g["none"]) == 20
    assert {w["lang"] for w in g["wishes"]} == {"de", "en"}
    assert {w["lang"] for w in g["none"]} == {"de", "en"}
    assert sum(1 for w in g["wishes"] if w.get("before")) >= 5
    assert all(w["keywords"] for w in g["wishes"])
