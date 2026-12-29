"""A deleted memory entry leaves no content in assist-db (ASS-08-A3, ASS-08-A4).

Static checks of the migration that the module API of the personal area
needs; the live run is `tests/live/test_me_v2_live.py`.
"""

from __future__ import annotations

import re

import pytest

from app.db.migrate import down_migrations, migrations


def _function(sql: str, name: str) -> str:
    """The body of the last definition of `assist.<name>` in `sql`."""
    found = re.findall(
        rf"CREATE (?:OR REPLACE )?FUNCTION assist\.{name}\(.*?\$\$(.*?)\$\$", sql, flags=re.S
    )
    assert found, name
    return str(found[-1])


def _latest(name: str) -> tuple[int, str]:
    for version, sql in reversed(migrations()):
        if re.search(rf"CREATE (?:OR REPLACE )?FUNCTION assist\.{name}\(", sql):
            return version, sql
    raise AssertionError(name)


@pytest.mark.req("FA-52")
def test_forgetting_deletes_the_row_and_keeps_only_id_and_reason() -> None:
    version, sql = _latest("memory_forget")
    body = _function(sql, "memory_forget")
    assert re.search(r"DELETE FROM assist\.memory_entries", body)
    assert "deleted_at = now()" not in body
    assert "INSERT INTO assist.memory_deletions" in body
    # Rows the old function only marked lose their content in the same step.
    assert re.search(r"DELETE FROM assist\.memory_entries\s+WHERE deleted_at IS NOT NULL", sql)
    assert version in dict(down_migrations())


@pytest.mark.req("FA-52")
def test_correcting_and_deleting_all_run_for_the_person_of_the_transaction_only() -> None:
    _, sql = _latest("memory_correct")
    for name in ("memory_correct", "memory_forget_all"):
        body = _function(sql, name)
        assert "current_setting('assist.principal', true)" in body, name
        assert "owner = v_owner" in body, name
        assert re.search(rf"REVOKE ALL ON FUNCTION assist\.{name}\(.*?\) FROM PUBLIC", sql), name
    assert re.search(r"GRANT EXECUTE ON FUNCTION assist\.memory_correct\(.*?\) TO assist_api;", sql)
    assert re.search(
        r"GRANT EXECUTE ON FUNCTION assist\.memory_forget_all\(.*?\) TO assist_api;", sql
    )
    # The person deletes her reminders; jobs and deliveries follow by the foreign key.
    assert "GRANT DELETE ON assist.reminders TO assist_api;" in sql
