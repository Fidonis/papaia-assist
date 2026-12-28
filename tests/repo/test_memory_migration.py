"""The memory model in assist-db (ASS-06, ASS-11; FA-50, DS-05, AR-10).

Read from the migrations as they are applied: the label, purpose and state
are closed sets, a source label needs its reference and a room label its
room, every deletion names its reason, and the erasure of a leaver reaches
every table keyed by the person, found from the columns of every table, with
each kept table named with its reason. The live proof is in
`tests/live/test_memory_model_live.py`.
"""

from __future__ import annotations

import re

import pytest
from repo.test_person_tables import PERSON_TABLES

from app.channels.web import ROOM_PREFIX
from app.core.group_rooms import ROOM_PREFIX as GROUP_PREFIX
from app.core.memory import LABELS, PURPOSES, STATES
from app.core.shared import ERASED_TABLES
from app.db.migrate import down_migrations, migrations


def _sql() -> str:
    return "\n".join(re.sub(r"--[^\n]*", "", sql) for _, sql in migrations())


def _model() -> str:
    [sql] = [s for v, s in migrations() if v == 19]
    return re.sub(r"--[^\n]*", "", sql)


def _set(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


@pytest.mark.req("FA-50")
def test_label_purpose_and_state_are_the_closed_sets_of_the_code() -> None:
    sql = " ".join(_model().split())
    assert f"label IN {_set(LABELS)}" in sql
    assert f"purpose IN {_set(PURPOSES)}" in sql
    assert f"state IN {_set(STATES)}" in sql
    # The old visibility column is replaced by the label.
    assert "DROP COLUMN visibility" in sql


@pytest.mark.req("FA-50")
def test_a_source_label_needs_its_reference_and_a_room_label_its_room() -> None:
    sql = " ".join(_model().split())
    assert "CHECK (label <> 'quelle' OR jsonb_array_length(source_refs) > 0)" in sql
    assert "CHECK (label <> 'raum' OR label_room IS NOT NULL)" in sql


@pytest.mark.req("FA-50")
def test_old_entries_become_personal_with_an_expiry() -> None:
    sql = " ".join(_model().split())
    assert "UPDATE assist.memory_entries" in sql
    assert "THEN 'raum' ELSE 'persoenlich' END" in sql
    assert "created_at = origin_at" in sql
    assert "expires_at = LEAST(coalesce(expires_at, origin_at + interval '1095 days')" in sql


@pytest.mark.req("DS-05")
def test_every_deletion_names_its_reason() -> None:
    sql = " ".join(_model().split())
    assert "reason IN ('person', 'expiry', 'leaver')" in sql


# A column that names whose row it is: the person, the owner of an entry, the
# channel principal of a case, or the assistant of the person's own core.
_KEY = re.compile(r"^\s+(person|owner|principal|assistant)\s", re.MULTILINE)

# Tables the erasure keeps, each with the reason (ADR 0042). A new table with
# a person, owner, principal or assistant column must be erased or named here.
KEPT = {
    "memory_deletions": "ids, owner and reason of deleted entries, re-applied after a restore"
    " (FA-52) so an erased entry cannot return; no content",
    "person_leavers": "the record that the account was deactivated and erased; it keeps the"
    " core from using the person and from erasing twice",
}
# Tables without a column of the person; they are not part of the erasure.
NO_PERSON = {
    "audit_outbox": "audit rows until papaia-audit acknowledged them; deleted then, and the"
    " erasure of audit rows follows the retention of papaia-audit (GV-01, ADR 0051)",
    "audit_outbox_state": "the one counter of the audit outbox",
    "erasure_proofs": "the proof itself: digest, time and counts",
    "governance": "append-only hash chain (SE-52, ADR 0009): ids and days, no content;"
    " a deleted link would break the proof of every later entry",
    "channel_tests": "digest of the person and the time of each test message of My area"
    " (F-ASS-15, MF-12); names no person, deleted by assist-api after 10 minutes",
    "inlet_seen": "webhook ids of due events for 24 hours; names no person (ADR 0041)",
    "room_checks": "rights checks per room key and minute: a time and a count; names no"
    " person, deleted by the gate after the minute (ASS-22-A11)",
    "room_mail_claims": "digests of sent mail notices of room reminders; names neither"
    " reminder nor person (ADR 0058)",
    "inbox": "no person key; an event is emptied (body '{}') once handled, and the events"
    " of a leaver are handled without an answer",
    "erasure_state": "applied position of the erasure journal (ADR 0048); names no person",
    "mandates": "mandates of the organisation",
    "usage_daily": "sums per day, function and catalog entry with the number of different"
    " persons, never who (ASS-37, ADR 0056)",
    "usage_seen": "digest of day, function, entry and person that counts a person once per"
    " row; kept for two days, then deleted by the counter itself (ADR 0056)",
    "tool_releases": "tool releases of the organisation",
    "workflow_releases": "workflow releases of the organisation",
    "web_sessions": "sign-in sessions of the pages: digests of the id, the person and the"
    " provider's session and tokens sealed with a key only in the memory of assist-api; a row"
    " ends with its session, a leaver's at the next refresh, and is deleted then (ADR 0061)",
}


def _tables_with_columns(sql: str) -> dict[str, str]:
    """Every table with the text of its columns, including those added later."""
    out = {
        m.group(1): m.group(2)
        for m in re.finditer(r"CREATE TABLE assist\.(\w+) \((.*?)\n\);", sql, re.DOTALL)
    }
    for m in re.finditer(r"ALTER TABLE assist\.(\w+)\s+(ADD COLUMN.*?);", sql, re.DOTALL):
        out[m.group(1)] = out.get(m.group(1), "") + "\n" + m.group(2).replace("ADD COLUMN", "   ")
    return out


def _erase_body() -> str:
    # The latest definition holds: a later migration replaces the function.
    bodies = re.findall(
        r"CREATE (?:OR REPLACE )?FUNCTION assist\.person_erase\(.*?\$\$(.*?)\$\$", _sql(), re.DOTALL
    )
    assert bodies
    return str(bodies[-1])


def _erased() -> set[str]:
    return set(re.findall(r"DELETE FROM assist\.(\w+)", _erase_body()))


@pytest.mark.req("DS-03", "AR-10")
def test_every_table_is_erased_kept_with_a_reason_or_holds_no_person() -> None:
    tables = _tables_with_columns(_sql())
    assert len(tables) == len(re.findall(r"CREATE TABLE assist\.", _sql()))
    assert set(tables) == _erased() | set(KEPT) | set(NO_PERSON)
    assert not _erased() & (set(KEPT) | set(NO_PERSON))
    assert all(len(reason) > 20 for reason in {**KEPT, **NO_PERSON}.values())


@pytest.mark.req("DS-03", "AR-10")
def test_the_erasure_of_a_leaver_reaches_every_table_keyed_by_the_person() -> None:
    keyed = {t for t, cols in _tables_with_columns(_sql()).items() if _KEY.search(cols)}
    # Found from the columns, so a later table cannot slip past.
    assert set(PERSON_TABLES) | {"cases", "sealed_grants", "delegations"} <= keyed
    assert keyed - set(KEPT) <= _erased()
    assert not keyed & set(NO_PERSON)


@pytest.mark.req("DS-03")
def test_the_proof_counts_every_erased_table_as_the_code_names_them() -> None:
    body = _erase_body()
    counted = set(re.findall(r"jsonb_build_object\('(\w+)', v_n\)", body))
    assert counted == _erased() == set(ERASED_TABLES)
    # Every count stays in the proof, also a zero.
    assert "value <> '0'" not in body


@pytest.mark.req("DS-03", "AR-10")
def test_the_database_holds_the_clock_and_the_period_of_a_leaver() -> None:
    sql = " ".join(_model().split())
    # The caller's clock may run late, never ahead of the database.
    assert sql.count("v_now timestamptz := LEAST(p_now, now());") == 2
    assert "p_now" not in re.sub(r"LEAST\(p_now, now\(\)\)|p_now timestamptz", "", sql)
    assert "OR p_after_days NOT BETWEEN 0 AND 90 THEN" in sql
    assert "v_left.deactivated_at + make_interval(days => p_after_days) > v_now" in sql
    # Erased once: a later run writes no second proof.
    assert "erased_at timestamptz" in sql
    assert "IF v_left.erased_at IS NOT NULL THEN RETURN NULL;" in sql
    assert "UPDATE assist.person_leavers SET erased_at = v_now" in sql


@pytest.mark.req("AR-10")
def test_only_the_core_runs_retention_and_no_service_marks_a_leaver() -> None:
    sql = " ".join(_sql().split())
    assert (
        "GRANT EXECUTE ON FUNCTION assist.memory_expire(timestamptz, integer) TO assist_core;"
        in sql
    )
    assert (
        "GRANT EXECUTE ON FUNCTION assist.person_erase(timestamptz, integer) TO assist_core;" in sql
    )
    # The proof is for the operator: no service reads it.
    assert not re.search(r"GRANT [A-Z, ]+ ON assist\.erasure_proofs", sql)
    # Marking a leaver is an operator step with the owner role; no service may do it.
    assert (
        "REVOKE ALL ON FUNCTION assist.person_deactivate(text, timestamptz, text, text)"
        " FROM PUBLIC;" in sql
    )
    assert not re.search(r"GRANT EXECUTE ON FUNCTION assist\.person_deactivate", sql)


@pytest.mark.req("DS-03", "AR-10")
def test_the_erasure_keys_cases_by_the_record_and_drafts_and_mutes_by_the_room() -> None:
    # The core sets the person freely; the channel principal comes from the
    # operator's record of the leaver, never from the caller. All persons share
    # one assistant (ADR 0060), so the id of the record selects no rows.
    sql = " ".join(_sql().split())
    assert "channel_principal text NOT NULL" in sql
    assert "assistant text NOT NULL" in sql
    assert re.search(
        r"FUNCTION assist\.person_erase\( p_now timestamptz, p_after_days integer \)", sql
    )
    body = " ".join(_erase_body().split())
    assert "DELETE FROM assist.cases WHERE principal = v_left.channel_principal;" in body
    direct = f"room = '{ROOM_PREFIX}' || v_person"
    assert f"workflow_drafts WHERE {direct};" in body
    # Of the group rooms only the mutes of those that just went.
    assert f"array_agg('{GROUP_PREFIX}' || gone.id)" in body
    assert f"room_mutes WHERE {direct} OR room = ANY (v_rooms);" in body
    assert "v_left.assistant" not in body
    assert "p_channel" not in body and "p_assistant" not in body
    deactivate = re.search(r"FUNCTION assist\.person_deactivate\(.*?\$\$(.*?)\$\$", sql)
    assert deactivate is not None
    assert "channel_principal, assistant" in deactivate.group(1)


@pytest.mark.req("DS-03", "DS-08")
def test_export_and_erasure_reach_a_person_named_inside_a_value() -> None:
    # tests/guarantee/test_export_live.py shows both on a database; it runs by hand.
    [*_, export] = re.findall(
        r"CREATE OR REPLACE FUNCTION assist\.export_person\(.*?\$\$(.*?)\$\$", _sql(), re.DOTALL
    )
    export = " ".join(export.split())
    assert f"format('room = %L || $1', '{ROOM_PREFIX}')" in export
    assert "c.table_name IN ('room_mutes', 'workflow_drafts')" in export
    assert "(scope = ''person'' AND value = $1)" in export
    assert "detail ->> ''value'' = $1" in export
    assert "right(object, length($1) + 1) = '':'' || $1" in export
    erase = " ".join(_erase_body().split())
    assert "DELETE FROM assist.stops WHERE scope = 'person' AND value = v_person;" in erase


@pytest.mark.req("AR-10")
def test_the_model_migration_has_a_step_back() -> None:
    assert 19 in dict(down_migrations())
