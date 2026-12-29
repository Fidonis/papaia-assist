"""Strict separation per person on every route of assist-api (ASS-02-A1, ASS-04-A4; AR-10).

`anna` has a memory entry with MARKE-G-A, a chat conversation with MARKE-C-A
and a follow-up with MARKE-E-A in her export. `ben` signs in with his own token
and calls every route of the service: nothing of Anna's comes back, and a
route that names one of her ids answers exactly like one that names no row.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from fastapi.routing import APIRoute

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core.content import DataClass
from app.core.memory import MemoryEntry, SourceRef
from app.core.shared import MemoryShared

from .asgi import Client

MARKS = ("MARKE-G-A", "MARKE-C-A", "MARKE-E-A")
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"}), azp="assist-web"),
    "t-ben": Caller("ben", frozenset({"assist-member"}), azp="assist-web"),
}
# Values for path parameters: Anna's ids wherever a route takes one.
PARAMS = {
    "assistant_id": "a-anna",
    "scope": "assistant",
    "value": "a-anna",
    "group": "language",
    "item": "1",
    "operation": "delete",
    "category": "memory",
}


def _entry(owner: str, content: str) -> MemoryEntry:
    # Created now: an entry beyond the organisation's ceiling is never shown.
    now = int(time.time())
    return MemoryEntry(
        owner,
        content,
        "preference",
        f"web:{owner}",
        "m1",
        now,
        "persoenlich",
        True,
        None,
        False,
        created_at=now,
    )


async def _export(person: str) -> dict[str, Any]:
    rows = {"anna": [{"owner": "anna", "content": "MARKE-E-A"}]}
    return {"person": person, "tables": {"cases": rows.get(person, [])}}


def _client(*, shared: bool) -> tuple[Client, Installation, list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    s = Installation(
        chat=MemoryWebChat(),
        exporter=_export,
        shared=MemoryShared() if shared else None,
        audit=AuditLog(emit=rows.append),
    )
    if s.shared is not None:
        anna_id = asyncio.run(s.shared.remember(_entry("anna", "MARKE-G-A")))
    else:
        anna_id = s.memory.add(_entry("anna", "MARKE-G-A"))
    asyncio.run(s.chat.add("anna", "person", "Bitte MARKE-C-A merken", "k-anna-1"))
    asyncio.run(s.chat.add("anna", "assistant", "Gern, MARKE-C-A.", "k-anna-2"))
    return Client(create_app(s, StaticVerifier(TOKENS))), s, rows, anna_id


def _page(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer t-{who}", "Cookie": "assist_csrf=c1"}


def _api(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer t-{who}", "Idempotency-Key": "i1", "If-Match": "*"}


def _routes(c: Client) -> list[tuple[str, str]]:
    out = []
    for r in c.app.routes:
        if not isinstance(r, APIRoute):
            continue
        for method in sorted(r.methods or ()):
            path = r.path
            for name, value in PARAMS.items():
                path = path.replace("{" + name + "}", value)
            out.append((method, path))
    return out


@pytest.mark.req("AR-10", "SE-06")
@pytest.mark.parametrize("shared", [False, True])
def test_no_route_gives_ben_anything_of_anna(shared: bool) -> None:
    c, s, _, anna_id = _client(shared=shared)
    seen = 0
    for method, path in _routes(c):
        headers = _api("ben") if path.startswith("/api/") else _page("ben")
        form = {"csrf": "c1", "entry": str(anna_id), "grant": "g1", "text": "Hallo"}
        r = c.request(method, path, headers=headers, data=form if method == "POST" else None)
        seen += 1
        for mark in MARKS:
            assert mark not in r.text, (method, path)
    assert seen > 20  # every route of the service, not a hand-picked few
    # Nothing Ben did reached Anna's rows.
    lines = asyncio.run(s.chat.lines("anna"))
    assert [ln.text for ln in lines][:2] == ["Bitte MARKE-C-A merken", "Gern, MARKE-C-A."]
    memory = asyncio.run(s.shared.memory("anna")) if s.shared else s.memory.view("anna")
    assert [e.content for _, e in memory] == ["MARKE-G-A"]


@pytest.mark.req("AR-10", "FA-52")
@pytest.mark.parametrize("shared", [False, True])
def test_a_foreign_memory_id_answers_like_one_that_does_not_exist(shared: bool) -> None:
    c, s, _, anna_id = _client(shared=shared)
    items = "/api/v2/me/memory_entries/items"
    foreign = c.post(f"{items}/{anna_id}/delete", headers=_api("ben"))
    missing = c.post(f"{items}/99999/delete", headers={**_api("ben"), "Idempotency-Key": "i2"})
    assert foreign.status_code == missing.status_code == 404
    assert foreign.text == missing.text
    memory = asyncio.run(s.shared.memory("anna")) if s.shared else s.memory.view("anna")
    assert [e.content for _, e in memory] == ["MARKE-G-A"]


@pytest.mark.req("DS-06", "DS-08")
def test_ben_exports_only_his_own_rows() -> None:
    c, _, _, _ = _client(shared=False)
    r = c.get("/api/v1/me/data/export", headers=_api("ben"))
    assert r.status_code == 200
    assert r.json()["person"] == "ben" and "MARKE" not in r.text


@pytest.mark.req("FA-52", "SE-52")
def test_a_person_deletes_her_conversation_and_only_her_own() -> None:
    c, s, rows, _ = _client(shared=False)
    asyncio.run(s.chat.add("ben", "person", "Bens Zeile", "k-ben-1"))
    asyncio.run(s.chat.set_waiting("anna", on=True))
    r = c.post(
        "/chat/clear",
        headers={**_page("anna"), "X-Correlation-ID": "0f0e0d0c-0b0a-4908-8706-050403020100"},
        data={"csrf": "c1"},
    )
    assert r.status_code == 303 and r.headers["location"] == "/chat"
    assert asyncio.run(s.chat.lines("anna")) == []
    assert not asyncio.run(s.chat.waiting("anna"))
    assert [ln.text for ln in asyncio.run(s.chat.lines("ben"))] == ["Bens Zeile"]
    [row] = [r for r in rows if r.get("operation") == "conversation_delete"]
    assert row["format"] == "papaia.audit/1" and row["sub"] == "anna"
    assert row["effect"] == "delete" and row["result"] == "allowed"
    assert row["correlation_id"] == "0f0e0d0c-0b0a-4908-8706-050403020100"
    assert "Bitte" not in json.dumps(rows) and "MARKE" not in json.dumps(rows)
    assert "t-anna" not in json.dumps(rows)


@pytest.mark.req("FA-52", "FA-50")
def test_the_deleted_conversation_takes_its_source_references_along() -> None:
    c, s, _, _ = _client(shared=True)
    assert s.shared is not None
    ref = SourceRef("docs", "page", "p-1", DataClass.INTERNAL)
    for person in ("anna", "ben"):
        asyncio.run(s.shared.mark_sources(person, f"web:{person}", (ref,)))
    assert c.post("/chat/clear", headers=_page("anna"), data={"csrf": "c1"}).status_code == 303
    assert asyncio.run(s.shared.recent_sources("anna", "web:anna", turns=5)) == []
    assert asyncio.run(s.shared.recent_sources("ben", "web:ben", turns=5)) == [ref]


@pytest.mark.req("SE-56")
def test_deleting_the_conversation_needs_the_form_token_and_takes_no_other_field() -> None:
    c, s, rows, _ = _client(shared=False)
    assert c.post("/chat/clear", headers=_page("anna"), data={"csrf": "x"}).status_code == 403
    r = c.post("/chat/clear", headers=_page("anna"), data={"csrf": "c1", "person": "ben"})
    assert r.status_code == 422
    assert len(asyncio.run(s.chat.lines("anna"))) == 2
    assert [r for r in rows if r.get("operation") == "conversation_delete"] == []


@pytest.mark.req("FA-52", "SE-52")
def test_deleting_a_memory_entry_writes_one_audit_row_without_content() -> None:
    c, s, rows, anna_id = _client(shared=True)
    items = c.get("/api/v2/me/memory_entries/items", headers=_api("anna")).json()["items"]
    r = c.post(
        f"/api/v2/me/memory_entries/items/{anna_id}/delete",
        headers={**_api("anna"), "If-Match": items[0]["etag"]},
    )
    assert r.status_code == 200
    assert isinstance(s.shared, MemoryShared) and asyncio.run(s.shared.memory("anna")) == []
    # The row goes into the outbox with the deletion itself (ADR 0051).
    rows = [*rows, *s.shared.outbox]
    [row] = [r for r in rows if r.get("operation") == "me_memory_delete"]
    assert (row["sub"], row["effect"], row["result"]) == ("anna", "delete", "allowed")
    assert "MARKE" not in json.dumps(rows)
