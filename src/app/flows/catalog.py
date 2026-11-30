"""Catalogue of approved workflows for papaia Flow (AR-09).

Effect on others arises only as a run in Flow. The definitions follow the
Flow workflow format v1beta1; their `assist/*` steps need the gate as action
provider (proposal papaia-flow 0002 d), so they are offered for import only
behind `ASSIST_FLOW_PROVIDER`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
CATALOG: dict[str, Path] = {p.stem: p for p in sorted(HERE.glob("*.yaml"))}
SWITCH = "ASSIST_FLOW_PROVIDER"


def load(name: str) -> dict[str, Any]:
    data = yaml.safe_load(CATALOG[name].read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{name} is not a workflow definition")
    return data


def installable(env: Mapping[str, str]) -> list[str]:
    return sorted(CATALOG) if env.get(SWITCH) == "1" else []
