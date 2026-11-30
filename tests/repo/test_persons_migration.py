"""The register of persons in assist-db (ASS-03, F-ASS-02 no. 5, AR-10, DS-03).

Read from the migrations as they are applied: the register holds the id of
the identity provider and the time it was first seen, no profile data; only
assist-api reads and adds rows, each only for the person of its transaction;
the erasure of a leaver empties it, and the step can be undone.
"""

from __future__ import annotations

import re

import pytest

from app.core.persons import PERSON_ID
from app.db.migrate import down_migrations, migrations

ROLES = ("assist_core", "assist_reader", "assist_gate", "assist_timer")


def _sql() -> str:
    return "\n".join(re.sub(r"--[^\n]*", "", sql) for _, sql in migrations())


def _table() -> str:
    m = re.search(r"CREATE TABLE assist\.persons \((.*?)\n\);", _sql(), re.DOTALL)
    assert m is not None
    return m.group(1)


@pytest.mark.req("DS-03", "SE-10")
def test_the_register_holds_the_id_and_the_first_time_only() -> None:
    # A column starts its line; a continued definition is indented further.
    columns = re.findall(r"^ {4}(\w+) ", _table(), re.MULTILINE)
    assert columns == ["person", "first_seen"]
    body = " ".join(_table().split())
    # The database refuses any other format, whatever a service hands it; the
    # pattern is the one the code checks.
    assert f"CHECK (person ~ '^{PERSON_ID.pattern}$')" in body
    assert not re.search(r"ALTER TABLE assist\.persons\s+ADD", _sql())


@pytest.mark.req("AR-10")
def test_a_service_sees_and_adds_only_the_person_of_its_transaction() -> None:
    sql = _sql()
    assert "ALTER TABLE assist.persons ENABLE ROW LEVEL SECURITY;" in sql
    assert "ALTER TABLE assist.persons FORCE ROW LEVEL SECURITY;" in sql
    [rule] = re.findall(r"CREATE POLICY \w+ ON assist\.persons\s+(.*?);", sql, re.DOTALL)
    own = "person = current_setting('assist.principal', true)"
    assert " ".join(rule.split()) == f"USING ({own}) WITH CHECK ({own})"
    grants = [
        " ".join(st.split())
        for st in sql.split(";")
        if re.search(r"GRANT .* ON assist\.persons\b", " ".join(st.split()))
    ]
    assert grants == ["GRANT SELECT, INSERT ON assist.persons TO assist_api"]
    assert not any(role in g for g in grants for role in ROLES)


@pytest.mark.req("DS-03")
def test_the_erasure_of_a_leaver_empties_the_register_and_the_step_can_be_undone() -> None:
    bodies = re.findall(
        r"CREATE (?:OR REPLACE )?FUNCTION assist\.person_erase\(.*?\$\$(.*?)\$\$", _sql(), re.DOTALL
    )
    assert "DELETE FROM assist.persons WHERE person = v_person;" in bodies[-1]
    [(version, _)] = [(v, s) for v, s in migrations() if "CREATE TABLE assist.persons" in s]
    down = dict(down_migrations())[version]
    assert "DROP TABLE assist.persons;" in down
    assert "DELETE FROM assist.persons" not in down
