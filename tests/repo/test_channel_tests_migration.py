"""The count of test messages in assist-db holds no person (F-ASS-15, MF-12; AR-10, DS-03).

Read from the migrations as they are applied: one digest of the person and
the time of each accepted test message, nothing else; only assist-api reads,
adds and deletes rows, and the step can be undone. The statements run live in
`tests/live/test_channel_tests_live.py`.
"""

from __future__ import annotations

import re

import pytest

from app.core.channel_test import mark
from app.db.migrate import down_migrations, migrations


def _sql(parts: list[tuple[int, str]]) -> str:
    return "\n".join(re.sub(r"--[^\n]*", "", sql) for _, sql in parts)


def _table() -> str:
    found = re.search(
        r"CREATE TABLE assist\.channel_tests \((.*?)\n\);", _sql(migrations()), re.DOTALL
    )
    assert found is not None
    return found.group(1)


@pytest.mark.req("AR-10", "DS-03")
def test_the_table_holds_a_digest_and_a_time_only() -> None:
    body = _table()
    assert re.findall(r"^ {4}(\w+) ", body, re.MULTILINE) == ["mark", "at"]
    assert "CHECK (mark ~ '^[0-9a-f]{64}$')" in " ".join(body.split())
    assert not re.search(r"\b(person|sub|subject|owner|body|content)\b", body)
    assert re.fullmatch(r"[0-9a-f]{64}", mark("7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"))


@pytest.mark.req("AR-10")
def test_only_assist_api_reads_adds_and_deletes() -> None:
    sql = " ".join(_sql(migrations()).split())
    grants = [
        g.strip() for g in sql.split(";") if g.strip().startswith("GRANT") and "channel_tests" in g
    ]
    assert grants == ["GRANT SELECT, INSERT, DELETE ON assist.channel_tests TO assist_api"]


@pytest.mark.req("OP-06")
def test_the_step_back_removes_the_table() -> None:
    [(version, _)] = [(v, s) for v, s in migrations() if "CREATE TABLE assist.channel_tests" in s]
    assert "DROP TABLE assist.channel_tests;" in dict(down_migrations())[version]
