"""Every table of a person's conversation, memory or reminders has a row rule (ASS-02-A4, AR-10).

The rule is read from the migrations as they are applied, so a table added
later (reminders, room memory) cannot land without one. A service that has
not set `assist.principal` for its transaction then gets no row at all; the
live proof runs in `tests/guarantee/test_db_live.py`.
"""

from __future__ import annotations

import re

import pytest

from app.db.migrate import migrations

# Tables that hold what a person said, asked to keep or asked to be reminded of.
PERSON_TABLES = {
    "memory_entries": "owner",
    "memory_log": "person",
    "memory_source_marks": "person",
    "reminders": "owner",
    "web_chat_lines": "person",
    "web_chat_waiting": "person",
}
# Tables of a group room: rows only for members of the room (F-ASS-17, sicherheit 2.4).
ROOM_TABLES = {
    "rooms": "id",
    "room_members": "room",
    "room_messages": "room",
    "room_asks": "room",
    # The note on withheld content and the read mark: the person's own rows (ADR 0057).
    "room_notices": "room",
    "room_reads": "room",
    # Room memory and room reminders belong to the room (ADR 0058).
    "room_memory": "room",
    "room_reminders": "room",
}
# Room tables whose rows belong to one member: the rule names her too.
ROOM_OWN = ("room_notices", "room_reads")
# A table whose name says it holds such content must be listed above.
CONTENT_NAME = re.compile(r"(memory|remind|chat|conversation|message)")
# Content-free logs and keys: no text of the person, read only by one service.
NOT_CONTENT = {
    "memory_deletions": "ids of deleted entries with the reason, written by the functions only",
    "memory_entry_owners": "entry id and owner, kept by a trigger, read by the refusal function"
    " only; no service has a right on it (ADR 0051)",
    "reminder_deliveries": "reminder id, due time, attempt and key of a delivery, no text",
}


def _sql() -> str:
    # Comments out, so a rule that is only described does not count.
    return "\n".join(re.sub(r"--[^\n]*", "", sql) for _, sql in migrations())


def _tables(sql: str) -> set[str]:
    return set(re.findall(r"CREATE TABLE assist\.(\w+)", sql))


@pytest.mark.req("AR-10")
def test_every_content_table_of_a_person_is_listed() -> None:
    named = {t for t in _tables(_sql()) if CONTENT_NAME.search(t)}
    assert named - set(PERSON_TABLES) - set(ROOM_TABLES) - set(NOT_CONTENT) == set()


@pytest.mark.req("AR-10")
@pytest.mark.parametrize(("table", "column"), sorted(PERSON_TABLES.items()))
def test_a_person_table_shows_rows_only_to_the_person_set_for_the_transaction(
    table: str, column: str
) -> None:
    sql = _sql()
    assert f"ALTER TABLE assist.{table} ENABLE ROW LEVEL SECURITY;" in sql
    # FORCE: also the owner of the table, which runs the security definer functions.
    assert f"ALTER TABLE assist.{table} FORCE ROW LEVEL SECURITY;" in sql
    rule = re.search(rf"CREATE POLICY \w+ ON assist\.{table}\s+(.*?);", sql, re.DOTALL)
    assert rule is not None, table
    body = " ".join(rule.group(1).split())
    own = f"{column} = current_setting('assist.principal', true)"
    assert body.startswith(f"USING ({own}")
    assert f"WITH CHECK ({own})" in body
    # One rule per table: a second permissive one would widen the first.
    assert len(re.findall(rf"CREATE POLICY \w+ ON assist\.{table}\b", sql)) == 1


def _grants_to(role: str, sql: str) -> list[str]:
    statements = (" ".join(st.split()) for st in sql.split(";"))
    return [st for st in statements if st.startswith("GRANT") and re.search(rf"\b{role}\b", st)]


@pytest.mark.req("AR-10", "FA-61")
def test_the_due_service_sees_only_job_id_kind_and_due_time() -> None:
    # ASS-14-A5: the role assist_timer reads no text of a memory entry or reminder.
    sql = _sql()
    assert sorted(_grants_to("assist_timer", sql)) == [
        "GRANT SELECT (job_id, kind, due_at, fired_at), UPDATE (fired_at)"
        " ON assist.timer_jobs TO assist_timer",
        "GRANT USAGE ON SCHEMA assist TO assist_timer",
    ]


@pytest.mark.req("AR-10", "SE-10")
@pytest.mark.parametrize(("table", "column"), sorted(ROOM_TABLES.items()))
def test_a_room_table_shows_rows_only_to_members_of_the_room(table: str, column: str) -> None:
    # ASS-21-A3 in the database: who is no member gets no row of the room.
    sql = _sql()
    assert f"ALTER TABLE assist.{table} ENABLE ROW LEVEL SECURITY;" in sql
    rules = re.findall(rf"CREATE POLICY \w+ ON assist\.{table}\s+(.*?);", sql, re.DOTALL)
    assert rules, table
    for rule in rules:
        body = " ".join(rule.split())
        assert f"assist.room_member({column})" in body, (table, body)
    if table in ROOM_OWN:
        own = "person = current_setting('assist.principal', true)"
        assert all(own in " ".join(r.split()) for r in rules), table
        assert f"ALTER TABLE assist.{table} FORCE ROW LEVEL SECURITY;" in sql
    # No grant to assist-core or the due service: only assist-api reads rooms.
    for role in ("assist_core", "assist_timer"):
        assert not any(f"assist.{table} " in g for g in _grants_to(role, sql)), (table, role)


@pytest.mark.req("AR-10", "NF-05")
@pytest.mark.parametrize(
    ("table", "columns"),
    [
        ("room_memory", "(body, changed_by, changed_at, version)"),
        ("room_reminders", "(state, changed_by, changed_at)"),
    ],
)
def test_the_evidence_of_a_room_entry_or_reminder_cannot_be_rewritten(
    table: str, columns: str
) -> None:
    # ADR 0058: who created it, when, from which line and in which room stays as written.
    sql = _sql()
    grants = [g for g in _grants_to("assist_api", sql) if f"ON assist.{table} " in g]
    updates = [g for g in grants if "UPDATE" in g]
    assert updates == [f"GRANT UPDATE {columns} ON assist.{table} TO assist_api"], grants
    assert not any(re.search(r"\bUPDATE\b(?! \()", g) for g in grants), grants
    # A row is created only in the name of the person of the transaction.
    rules = re.findall(rf"CREATE POLICY \w+ ON assist\.{table}\s+(.*?);", sql, re.DOTALL)
    inserts = [" ".join(r.split()) for r in rules if "FOR INSERT" in r]
    assert len(inserts) == 1, rules
    assert "created_by = current_setting('assist.principal', true)" in inserts[0]
    assert all("FOR ALL" not in r and "FOR" in r for r in rules), rules
