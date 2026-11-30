"""The round trip's database is the add-on's database (ASS-41; OP-05, OP-06).

`tests/live/roundtrip/compose.yml` publishes a port for the steps the test runs
from the checkout; everything else must stay as in the add-on, or the round
trip would prove a different database. `make test` leaves the round trip out
(it needs a container engine), `make test-roundtrip` runs it alone.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ROUNDTRIP = ROOT / "tests" / "live" / "roundtrip" / "compose.yml"
ADDON = ROOT / "deploy" / "papaia-addon" / "docker-compose.yml"
SAME = ("read_only", "cap_drop", "cap_add", "security_opt", "tmpfs", "entrypoint")


def _db(path: Path) -> dict[str, Any]:
    service: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))["services"][
        "assist-db"
    ]
    return service


def _recipe(target: str) -> str:
    lines = (ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{target}:"))
    body = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        body.append(line)
    return "\n".join(body)


@pytest.mark.req("OP-05")
def test_roundtrip_database_has_the_hardening_of_the_addon() -> None:
    ours, addon = _db(ROUNDTRIP), _db(ADDON)
    for key in SAME:
        assert ours[key] == addon[key], key
    assert ours["environment"]["POSTGRES_DB"] == addon["environment"]["POSTGRES_DB"]
    assert ours["environment"]["POSTGRES_USER"] == addon["environment"]["POSTGRES_USER"]
    assert ours["volumes"][0] == addon["volumes"][0] == "assist-db-data:/var/lib/postgresql"
    start = ours["volumes"][1]
    assert (ROUNDTRIP.parent / start["source"]).resolve() == (
        ADDON.parent / "integration" / "assist-db"
    )
    assert start["read_only"] is True


@pytest.mark.req("OP-05")
def test_roundtrip_database_binds_to_the_loopback_only() -> None:
    [port] = _db(ROUNDTRIP)["ports"]
    assert re.fullmatch(r"127\.0\.0\.1:\$\{ASSIST_ROUNDTRIP_DB_PORT:-\}:5432", port)
    assert "${ASSIST_ROUNDTRIP_DB_PASSWORD:?" in ROUNDTRIP.read_text(encoding="utf-8")


@pytest.mark.req("OP-10")
def test_make_targets_keep_the_round_trip_out_of_the_unit_run() -> None:
    assert "not roundtrip" in _recipe("test")
    assert "-m roundtrip" in _recipe("test-roundtrip")
    assert "tests/live/test_install_roundtrip_live.py" in _recipe("test-roundtrip")
