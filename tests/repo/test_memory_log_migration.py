"""The memory log, the owner index and the audit outbox in assist-db (ASS-10-A4, GV-01).

Read from the migrations as they are applied. The outbox is the kit's; the
services append, only assist-api reads and deletes it for the delivery. Only
the services that run steps or serve the person's own area read content,
always under the row rule of the person set for the transaction; nobody
reads the owner index. The live proof is `tests/live/test_memory_log_live.py`.
"""

from __future__ import annotations

import re

import pytest
from papaia_kit.audit.outbox import outbox_ddl
from repo.test_person_tables import PERSON_TABLES

from app.core.memory_log import OPERATIONS, ROLES
from app.db.migrate import down_migrations, migrations


def _sql() -> str:
    return "\n".join(re.sub(r"--[^\n]*", "", sql) for _, sql in migrations())


def _flat(sql: str) -> str:
    return " ".join(sql.split())


def _tight(sql: str) -> str:
    return re.sub(r"\s*([(),])\s*", r"\1", _flat(sql))


def _grants(sql: str) -> list[str]:
    return [g for g in (_flat(st) for st in sql.split(";")) if g.startswith("GRANT")]


@pytest.mark.req("SE-52")
def test_the_outbox_tables_are_the_kits_in_the_schema_of_the_module() -> None:
    sql = _tight(_sql())
    for statement in outbox_ddl("postgres"):
        # The quarantine's two tables belong to a writer that sets `source` (contract
        # audit.md); the module's writer does not, so its schema has no quarantine.
        if re.search(r"\baudit_outbox_(quarantine|breaker)\b", statement):
            continue
        ours = _tight(statement).replace("IF NOT EXISTS ", "")
        ours = re.sub(r"\b(audit_outbox(?:_state)?)\b", r"assist.\1", ours)
        assert ours in sql, statement


@pytest.mark.req("SE-52", "AR-10")
def test_the_services_append_to_the_outbox_and_only_assist_api_delivers() -> None:
    outbox = [g for g in _grants(_sql()) if "audit_outbox" in g]
    assert sorted(outbox) == [
        "GRANT INSERT ON assist.audit_outbox TO assist_api, assist_core",
        "GRANT INSERT ON assist.audit_outbox TO assist_gate",
        "GRANT SELECT (id, last_source_seq), UPDATE (last_source_seq)"
        " ON assist.audit_outbox_state TO assist_api, assist_core",
        "GRANT SELECT (id, last_source_seq), UPDATE (last_source_seq)"
        " ON assist.audit_outbox_state TO assist_gate",
        "GRANT SELECT, DELETE ON assist.audit_outbox TO assist_api",
    ]


@pytest.mark.req("SE-41")
def test_the_log_is_append_only_and_has_the_closed_sets_of_the_code() -> None:
    sql = _flat(_sql())
    assert "operation IN (" + ", ".join(f"'{o}'" for o in OPERATIONS) + ")" in sql
    assert "role IN (" + ", ".join(f"'{r}'" for r in (*ROLES, "none")) + ")" in sql
    log = [g for g in _grants(_sql()) if "memory_log" in g]
    assert sorted(log) == [
        "GRANT INSERT ON assist.memory_log TO assist_core",
        "GRANT SELECT, INSERT ON assist.memory_log TO assist_api",
    ]


@pytest.mark.req("SE-41", "AR-10")
def test_no_service_reads_the_owner_index_and_only_assist_api_reports_a_refusal() -> None:
    grants = _grants(_sql())
    assert not [g for g in grants if "memory_entry_owners" in g]
    assert [g for g in grants if "memory_refused" in g] == [
        "GRANT EXECUTE ON FUNCTION assist.memory_refused(text, text, text, text) TO assist_api"
    ]
    # The function answers nothing to its caller.
    assert re.search(r"FUNCTION assist\.memory_refused\([^)]*\) RETURNS void", _sql())


@pytest.mark.req("SE-41")
def test_only_the_services_of_the_steps_and_the_own_area_read_content() -> None:
    """ASS-10-A4: content is read by assist-core and assist-api under the row rule only."""
    readers: dict[str, set[str]] = {}
    for g in _grants(_sql()):
        m = re.match(r"GRANT (.*?) ON assist\.(\w+) TO (.*)$", g)
        if m and m.group(2) in PERSON_TABLES and "SELECT" in m.group(1):
            readers.setdefault(m.group(2), set()).update(r.strip() for r in m.group(3).split(","))
    assert set(readers) <= set(PERSON_TABLES)
    assert set().union(*readers.values()) <= {"assist_api", "assist_core"}
    assert "assist_gate" not in str(readers) and "assist_timer" not in str(readers)


@pytest.mark.req("SE-41")
def test_the_log_migration_has_a_step_back() -> None:
    [down] = [s for v, s in down_migrations() if v == 27]  # noqa: PLR2004
    for dropped in ("memory_log", "memory_entry_owners", "audit_outbox", "audit_outbox_state"):
        assert f"DROP TABLE assist.{dropped};" in down
    assert "DROP FUNCTION assist.memory_refused(text, text, text, text);" in down
    assert "memory_log" not in down.split("DROP FUNCTION")[0]
