"""No silent insight for the administration, and the log of memory operations (ASS-10; ADR 0051).

ASS-10-A1: no route answers the administration with someone's memory; the
module's OpenAPI document holds no operation that returns another person's
content. ASS-10-A2: `ada` (administration) names an entry id of `anna`: she
is refused like for a missing id, and `anna`'s log names the attempt with
time and role. ASS-10-A3: stored, used, changed, exported and deleted give
five lines in `anna`'s log without content, each with one audit row in the
outbox. The database side is checked live in
`tests/live/test_memory_log_live.py`.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from app.api.auth import Caller
from app.core.memory_log import LogLine
from app.core.shared import MemoryShared

from .test_me_v2 import BASE, ITEMS, MARK, h, items, key, seed, setup

ADMIN = frozenset({"assist-admin"})
BOTH = frozenset({"assist-admin", "assist-member"})


def _shared(s: Any) -> MemoryShared:
    assert isinstance(s.shared, MemoryShared)
    return s.shared


def _log(s: Any, person: str) -> list[LogLine]:
    return list(asyncio.run(_shared(s).memory_log(person)))


def _token(tokens: Any, sub: str, roles: frozenset[str]) -> str:
    value = str(tokens.token(sub=sub))
    tokens.callers[value] = Caller(sub, roles, azp="papaia-me")
    return value


def _act(c: Any, token: str, eid: int | str, operation: str, etag: str = '"x"') -> Any:
    return c.post(
        f"{ITEMS}/{eid}/{operation}",
        headers=h(token, **{"If-Match": etag, "Idempotency-Key": key()}),
        json={"text": "Neu."} if operation == "update" else None,
    )


@pytest.mark.req("SE-41", "DS-06")
def test_an_admin_token_is_refused_on_entries_and_the_attempt_is_in_the_owners_log() -> None:
    c, s, tokens = setup()
    (eid,) = seed(s, "anna", f"Projekt {MARK} ist geheim.")
    admin = _token(tokens, "ada", ADMIN)
    for operation in ("update", "delete"):
        r = _act(c, admin, eid, operation)
        assert r.status_code == 403, r.text
        assert r.json()["code"] == "forbidden"
        assert MARK not in r.text
    assert r.headers["cache-control"] == "no-store"
    assert [e.content for _, e in asyncio.run(_shared(s).memory("anna"))] == [
        f"Projekt {MARK} ist geheim."
    ]
    for path in (BASE, ITEMS, f"{BASE}/data/export", f"{BASE}/data/activity"):
        r = c.get(path, headers=h(admin))
        assert r.status_code == 403, path
        assert MARK not in r.text
    lines = _log(s, "anna")
    assert [(ln.operation, ln.entry, ln.role) for ln in lines] == [
        ("refused", str(eid), "assist-admin"),
        ("refused", str(eid), "assist-admin"),
    ]
    assert all(ln.at > 0 for ln in lines)
    # The attempt is no line of ada's: she learns nothing about the entry.
    assert _log(s, "ada") == []
    denied = [r for r in _shared(s).outbox if r["result"] == "denied"]
    assert len(denied) == 2
    assert {(r["sub"], r["object_ref"]["id"]) for r in denied} == {("ada", str(eid))}
    assert MARK not in json.dumps(_shared(s).outbox)


@pytest.mark.req("SE-41", "AR-10")
def test_an_admin_who_is_also_a_member_gets_not_found_as_for_a_missing_id() -> None:
    c, s, tokens = setup()
    (eid,) = seed(s, "anna", "Kurze Antworten.")
    ada = _token(tokens, "ada", BOTH)
    foreign = _act(c, ada, eid, "delete")
    missing = _act(c, ada, 999_999, "delete")
    assert (foreign.status_code, missing.status_code) == (404, 404)
    assert foreign.json() == missing.json()
    assert items(c, ada)["items"] == []
    assert asyncio.run(_shared(s).memory("anna"))
    [line] = _log(s, "anna")
    assert (line.operation, line.entry, line.role) == ("refused", str(eid), "assist-admin")
    # A missing id is in no one's log, but both attempts are denied rows.
    assert _log(s, "ada") == []
    assert [r["object_ref"]["id"] for r in _shared(s).outbox if r["result"] == "denied"] == [
        str(eid),
        "999999",
    ]


@pytest.mark.req("SE-41")
def test_a_member_naming_anothers_entry_is_logged_with_the_member_role() -> None:
    c, s, tokens = setup()
    (eid,) = seed(s, "anna", "Kurze Antworten.")
    ben = tokens.token(sub="ben")
    assert _act(c, ben, eid, "update").status_code == 404
    [line] = _log(s, "anna")
    assert (line.operation, line.role) == ("refused", "assist-member")


@pytest.mark.req("SE-41", "SE-52")
def test_change_export_and_delete_are_logged_with_one_audit_row_each_without_content() -> None:
    c, s, tokens = setup()
    (eid,) = seed(s, "anna", f"Projekt {MARK} ist geheim.")
    t = tokens.token(sub="anna", auth_age=10)
    etag = items(c, t)["items"][0]["etag"]
    r = c.post(
        f"{ITEMS}/{eid}/update",
        headers=h(t, **{"If-Match": etag, "Idempotency-Key": key()}),
        json={"text": f"Projekt {MARK} ist offen."},
    )
    assert r.status_code == 200, r.text
    assert c.get(f"{BASE}/data/export", headers=h(t)).status_code == 200
    etag = items(c, t)["items"][0]["etag"]
    r = c.post(
        f"{ITEMS}/{eid}/delete", headers=h(t, **{"If-Match": etag, "Idempotency-Key": key()})
    )
    assert r.status_code == 200, r.text
    lines = _log(s, "anna")
    assert [(ln.operation, ln.entry, ln.count) for ln in lines] == [
        ("deleted", str(eid), 1),
        ("exported", "*", 1),
        ("changed", str(eid), 1),
    ]
    rows = _shared(s).outbox
    assert [r["operation"] for r in rows] == [
        "me_memory_update",
        "me_data_export",
        "me_memory_delete",
    ]
    assert [r["source_seq"] for r in rows] == [1, 2, 3]
    assert {r["sub"] for r in rows} == {"anna"}
    assert [r["correlation_id"] for r in rows] == [ln.correlation_id for ln in reversed(lines)]
    assert MARK not in json.dumps(rows) and MARK not in repr(lines)


@pytest.mark.req("SE-41", "FA-77")
def test_the_activity_answers_only_the_persons_own_writes_in_the_kit_shape() -> None:
    c, s, tokens = setup()
    eid, other = seed(s, "anna", "Kurze Antworten.", "Lange Antworten.")
    seed(s, "ben", "Bens Eintrag.")
    t = tokens.token(sub="anna", auth_age=10)
    listed = {i["id"]: i["etag"] for i in items(c, t)["items"]}
    assert _act(c, t, eid, "delete", listed[str(eid)]).status_code == 200
    r = c.post(
        f"{BASE}/memory_entries/delete_all",
        headers=h(t, **{"If-Match": items(c, t)["etag"], "Idempotency-Key": key()}),
    )
    assert r.status_code == 200, r.text
    ben = tokens.token(sub="ben")
    assert _act(c, ben, other, "delete").status_code == 404
    body = c.get(f"{BASE}/data/activity", headers=h(t)).json()
    assert [(e["group"], e["action"]) for e in body["entries"]] == [
        ("memory_entries", "delete_all"),
        ("memory_entries", "delete"),
    ]
    assert c.get(f"{BASE}/data/activity", headers=h(ben)).json() == {"entries": []}
    assert c.get(f"{BASE}/data/activity?person=ben", headers=h(t)).status_code == 400


@pytest.mark.req("SE-41", "AR-15")
def test_no_operation_of_the_module_returns_another_persons_memory() -> None:
    from app.api.operations import OPERATIONS  # noqa: PLC0415

    c, s, tokens = setup()
    seed(s, "anna", f"Projekt {MARK} ist geheim.")
    ada = _token(tokens, "ada", BOTH)
    for op in OPERATIONS:
        if op.method != "GET" or "{" in op.path:
            continue
        r = c.get(op.path, headers=h(ada))
        assert MARK not in r.text, op.name
    assert all(o.role != "assist-admin" or "memory" not in o.path for o in OPERATIONS)


@pytest.mark.req("SE-41")
def test_the_transparency_page_shows_the_log_without_content() -> None:
    c, s, tokens = setup()
    (eid,) = seed(s, "anna", f"Projekt {MARK} ist geheim.")
    ada = _token(tokens, "ada", ADMIN)
    _act(c, ada, eid, "delete")
    t = tokens.token(sub="anna", auth_age=10)
    assert c.get(f"{BASE}/data/export", headers=h(t)).status_code == 200
    page = c.get("/transparency", headers=h(t, **{"Accept-Language": "de"}))
    assert page.status_code == 200, page.text
    assert 'data-memory-log="refused"' in page.text
    assert 'data-memory-log="exported"' in page.text
    assert "Zugriff abgelehnt" in page.text and "Verwaltung" in page.text
    assert MARK not in page.text
    other = c.get("/transparency", headers=h(tokens.token(sub="ben")))
    assert "data-memory-log" not in other.text
