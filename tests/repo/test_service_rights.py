"""Every service has the database rights its own code needs (ADR 0002, ADR 0051).

A right that is missing shows only where the real role runs the statement: the stores of
the unit tests know no roles, and the owner of the database has every right.
"""

from __future__ import annotations

import pytest
from repo.service_rights import (
    OPENED_IN,
    OWNER,
    SHARED,
    missing,
    needs_of,
    openers,
    rights_of,
    statements_of,
)

# (role, method) -> why the service never runs it although its code uses the name.
NEVER_RUN = {
    ("assist_core", "DbShared._journal"): "the person's page alone reads the journal",
    ("assist_core", "DbShared.forget_all"): "deleting all entries is a button of My area",
    ("assist_core", "DbShared.memory_log"): "the person's page alone reads the log",
    ("assist_core", "DbShared.note"): "an entry by hand comes from a form of assist-api",
    ("assist_core", "DbStopRegistry.set"): "assist-api alone sets a stop",
    ("assist_core", "DbWebChat.add"): "the core reads the lines; assist-api keeps them",
    ("assist_core", "DbWebChat.clear"): "assist-api deletes the conversation",
    ("assist_core", "DbWebChat.notice"): "assist-api keeps the notices",
    ("assist_core", "DbWebChat.waiting"): "assist-api shows the waiting state",
    ("assist_gate", "DbStopRegistry.set"): "assist-api alone sets a stop",
    ("assist_api", "DbShared.remember"): "assist-api keeps an entry through `note`",
}


@pytest.mark.req("SE-03")
def test_every_store_is_opened_by_a_known_service() -> None:
    known = {f for names in OPENED_IN.values() for f in names} | {*SHARED, *OWNER}
    assert openers() <= known


@pytest.mark.req("SE-03")
@pytest.mark.parametrize("role", sorted(OPENED_IN))
def test_a_service_has_every_right_its_code_needs(role: str) -> None:
    assert statements_of(role)
    lacking = missing(role, rights_of())
    assert {x for x in lacking if (role, x[0]) not in NEVER_RUN} == set()
    # An exception that no longer applies goes away.
    assert {m for r, m in NEVER_RUN if r == role} == {m for m, _, _ in lacking}


@pytest.mark.req("SE-03")
@pytest.mark.parametrize(
    ("migration", "role", "lack"),
    [
        ("0046", "assist_gate", ("GrantRows.drop_grant", "INSERT", "grant_revocations")),
        ("0047", "assist_gate", ("Outbox.append", "INSERT", "audit_outbox")),
        ("0048", "assist_core", ("DbShared.correct", "EXECUTE", "memory_correct")),
        ("0048", "assist_api", ("DbShared.clear_sources", "DELETE", "memory_source_marks")),
    ],
)
def test_the_check_finds_a_grant_that_is_missing(
    migration: str, role: str, lack: tuple[str, str, str]
) -> None:
    assert lack in missing(role, rights_of(without=[migration]))
    assert lack not in missing(role, rights_of())


@pytest.mark.req("SE-03")
def test_conditions_conflicts_and_locks_need_rights_of_their_own() -> None:
    rights = rights_of()

    def of(sql: str) -> set[tuple[str, str]]:
        return {(n.right, n.target) for n in needs_of(sql, rights)}

    assert of("DELETE FROM assist.stops WHERE scope = $1") == {
        ("DELETE", "stops"),
        ("SELECT", "stops"),
    }
    assert of("SELECT id FROM assist.reminders WHERE id = $1 FOR UPDATE") == {
        ("SELECT", "reminders"),
        ("UPDATE", "reminders"),
    }
    assert of(
        "INSERT INTO assist.person_settings (person, settings) VALUES ($1, $2)"
        " ON CONFLICT (person) DO UPDATE SET settings = $2"
    ) == {(right, "person_settings") for right in ("INSERT", "SELECT", "UPDATE")}
    assert of("SELECT assist.memory_forget($1)") == {("EXECUTE", "memory_forget")}
