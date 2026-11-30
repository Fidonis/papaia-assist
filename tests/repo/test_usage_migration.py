"""The usage tables in assist-db hold no person (ASS-37-A3, F-ASS-31; ADR 0056).

Read from the migrations as they are applied; the statement of the counter
runs live in `tests/live/test_usage_live.py`.
"""

from __future__ import annotations

import re

import pytest

from app.core.usage import FUNCTIONS
from app.db.migrate import down_migrations, migrations


def _sql(parts: list[tuple[int, str]]) -> str:
    return "\n".join(re.sub(r"--[^\n]*", "", sql) for _, sql in parts)


def _table(sql: str, name: str) -> str:
    found = re.search(rf"CREATE TABLE assist\.{name} \((.*?)\n\);", sql, re.DOTALL)
    assert found is not None, name
    return found.group(1)


def _columns(body: str) -> list[str]:
    return re.findall(r"^\s+(\w+)\s+(?:date|text|bigint|integer)\b", body, re.MULTILINE)


@pytest.mark.req("DS-06", "AR-10")
def test_the_usage_tables_have_no_column_for_a_person() -> None:
    sql = _sql(migrations())
    daily = _table(sql, "usage_daily")
    assert _columns(daily) == ["day", "function", "item", "count", "persons"]
    assert all(f"'{f}'" in daily for f in FUNCTIONS)
    seen = _table(sql, "usage_seen")
    assert _columns(seen) == ["day", "mark"]
    assert not re.search(r"\b(person|sub|subject|owner)\b", daily + seen)


@pytest.mark.req("DS-06", "AR-10")
def test_the_services_count_and_only_assist_api_reports() -> None:
    sql = " ".join(_sql(migrations()).split())
    grants = sorted(
        g.strip() for g in sql.split(";") if g.strip().startswith("GRANT") and "usage_" in g
    )
    services = "TO assist_api, assist_core, assist_gate"
    assert grants == [
        f"GRANT SELECT, INSERT, DELETE ON assist.usage_seen {services}",
        f"GRANT SELECT, INSERT, UPDATE ON assist.usage_daily {services}",
    ]
    # assist_reader and assist_timer see no usage; nobody updates or deletes a sum.
    assert "assist_reader" not in " ".join(grants) and "assist_timer" not in " ".join(grants)


@pytest.mark.req("OP-06")
def test_the_step_back_removes_both_tables() -> None:
    down = dict(down_migrations())[32]
    assert "DROP TABLE assist.usage_seen" in down and "DROP TABLE assist.usage_daily" in down
