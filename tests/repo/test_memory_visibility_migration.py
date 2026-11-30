"""A `quelle` entry whose source is no longer visible is blocked in assist-db (ASS-07).

Static checks of the migration; the live run against a database is listed
in the change's test plan.
"""

from __future__ import annotations

import re

import pytest

from app.db.migrate import down_migrations, migrations


def _latest(name: str) -> tuple[int, str]:
    for version, sql in reversed(migrations()):
        if re.search(rf"FUNCTION assist\.{name}\(", sql):
            return version, sql
    raise AssertionError(name)


@pytest.mark.req("FA-54", "AR-10")
def test_assist_core_blocks_only_an_active_source_entry_of_the_person_of_the_transaction() -> None:
    version, sql = _latest("memory_block")
    [body] = re.findall(r"CREATE FUNCTION assist\.memory_block\(.*?\$\$(.*?)\$\$", sql, flags=re.S)
    assert "SECURITY DEFINER" in sql
    assert "current_setting('assist.principal', true)" in body
    assert "owner = v_owner" in body
    assert "state = 'aktiv'" in body and "label = 'quelle'" in body
    assert "SET state = 'gesperrt'" in body
    # Nothing but the state changes: no content is read or written.
    assert "content" not in body
    assert re.search(r"REVOKE ALL ON FUNCTION assist\.memory_block\(bigint\) FROM PUBLIC;", sql)
    grants = re.findall(r"GRANT EXECUTE ON FUNCTION assist\.memory_block\(bigint\) TO (\w+);", sql)
    assert grants == ["assist_core"]
    assert version in dict(down_migrations())
    assert "DROP FUNCTION assist.memory_block(bigint)" in dict(down_migrations())[version]
