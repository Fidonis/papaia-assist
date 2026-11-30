"""Module API of the personal area, contract version 2 (ASS-08, ASS-09, PLT-57; D-08).

The kit's `me-v2` suite runs in the process against the app through the ASGI
transport, with person tokens that a stand-in verifier knows; the memory, the
reminders and the conversation are kept in the process (`MemoryShared`,
`MemoryReminders`, `MemoryWebChat`). The database side of a deletion is
checked live in `tests/live/test_me_v2_live.py`.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from papaia_kit.conformance.me_v2 import (
    Http,
    MeTarget,
    _Reply,  # noqa: PLC2701 - the suite's own answer type, filled from the ASGI client
    load_me_declaration,
    run_me_v2_suite,
)

from app.api.app import create_app
from app.api.auth import AuthError, Caller
from app.api.state import Installation
from app.core.memory import PERSONAL, ROOM, MemoryEntry
from app.core.shared import MemoryShared

from .asgi import Client

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "deploy" / "papaia-addon" / "papaia-app.yaml"
BASE = "/api/v2/me"
ITEMS = f"{BASE}/memory_entries/items"
MEMBER = frozenset({"assist-member"})
MARK = "MARKE-G-L"
NOW = int(time.time())


class Tokens:
    """Person tokens for the suite and the tests: opaque strings the verifier knows."""

    def __init__(self) -> None:
        self.callers: dict[str, Caller] = {}

    def token(
        self,
        *,
        sub: str,
        azp: str = "papaia-me",
        aud: str | list[str] = "assist-api",
        roles: Any = (),
        auth_age: int | None = None,
    ) -> str:
        del aud, roles  # the stand-in issues only for this module, with its member role
        value = f"t-{uuid.uuid4().hex}"
        auth_time = None if auth_age is None else int(time.time()) - auth_age
        self.callers[value] = Caller(sub, MEMBER, auth_time=auth_time, azp=azp)
        return value

    def verify(
        self, token: str, *, effect: str = "read", correlation_id: str | None = None
    ) -> Caller:
        try:
            return self.callers[token]
        except KeyError:
            raise AuthError("unknown token") from None


class AsgiHttp(Http):
    """The suite's HTTP through the ASGI transport of the test client."""

    def __init__(self, client: Client) -> None:
        super().__init__()
        self.client = client

    def send(
        self, method: str, url: str, body: bytes | None, headers: Any, timeout: float
    ) -> _Reply:
        parts = urlsplit(url)
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        r = self.client.request(method, path, content=body, headers=dict(headers))
        return _Reply(r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.content)


def setup(**kw: Any) -> tuple[Client, Installation, Tokens]:
    tokens = Tokens()
    state = Installation(shared=MemoryShared(), **kw)
    state.exporter = _exporter(state)
    return Client(create_app(state, tokens)), state, tokens


def _exporter(state: Installation) -> Any:
    """The export of assist-db in small: the person's rows of the three categories."""

    async def export(person: str) -> dict[str, Any]:
        assert state.shared is not None
        entries = await state.shared.memory(person)
        reminders = await state.reminders.active(person)
        lines = await state.chat.lines(person)
        return {
            "person": person,
            "tables": {
                "memory_entries": [{"id": i, "content": e.content} for i, e in entries],
                "reminders": [{"id": r.id, "text": r.text} for r in reminders],
                "web_chat_lines": [{"seq": ln.seq, "body": ln.text} for ln in lines],
            },
        }

    return export


def entry(owner: str, content: str, **kw: Any) -> MemoryEntry:
    base = MemoryEntry(
        owner,
        content,
        "preference",
        f"web:{owner}",
        "m1",
        NOW - 3600,
        PERSONAL,
        True,
        NOW + 400 * 86400,
        False,
        created_at=NOW - 3600,
    )
    return replace(base, **kw)


def seed(state: Installation, owner: str, *contents: str) -> list[int]:
    import asyncio  # noqa: PLC0415

    assert state.shared is not None
    shared = state.shared
    return [asyncio.run(shared.remember(entry(owner, c))) for c in contents]


def h(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


def key() -> str:
    return str(uuid.uuid4())


def items(c: Client, token: str) -> dict[str, Any]:
    r = c.get(ITEMS, headers=h(token))
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def audit_rows(state: Installation) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    state.audit._emit = rows.append  # noqa: SLF001 - collect the rows of this run
    return rows


# -- the kit suite ---------------------------------------------------------------


@pytest.mark.req("FA-77", "FA-52")
def test_the_kit_me_v2_suite_passes_against_the_module_api() -> None:
    c, s, tokens = setup()
    seed(s, "anna", "Ich bevorzuge kurze Antworten.")
    target = MeTarget(
        url=f"http://127.0.0.1{BASE}",
        declaration=load_me_declaration(MANIFEST),
        tokens=tokens,
        audience="assist-api",
        subject="anna",
    )
    result = run_me_v2_suite(target, http=AsgiHttp(c))
    failed = {k.name: k.failures for k in result.cases if k.failures}
    assert failed == {}
    assert [k.name for k in result.cases] == [
        "declaration",
        "unauthorized",
        "read",
        "precondition",
        "stale",
        "idempotency",
        "field-errors",
        "fresh-login",
        "deletion-receipt",
    ]
    assert dict(result.properties) == {}


@pytest.mark.req("FA-77")
def test_the_declaration_is_contract_version_2_and_names_the_me_entry() -> None:
    declaration = load_me_declaration(MANIFEST)
    assert declaration["api"] == 2
    assert declaration["exposes"] == "assist.me"
    memory = next(g for g in declaration["groups"] if g.get("role") == "memory")
    assert memory["id"] == "memory_entries"
    assert memory["kind"] == "collection"
    assert memory["delete_all"] is True
    keys = [f["key"] for f in memory["item"]["fields"]]
    assert keys == ["text", "origin", "label", "status", "expires"]
    categories = {c["id"]: c["erasure"] for c in declaration["data"]["categories"]}
    assert categories == {
        "memory": "self",
        "reminders": "self",
        "conversations": "self",
        "settings": "none",
        "journal": "none",
    }


# -- ASS-08 ------------------------------------------------------------------------


@pytest.mark.req("FA-52")
def test_three_entries_are_listed_with_content_origin_label_and_expiry() -> None:
    """ASS-08-A1: the person's area lists every entry with its four fields."""
    c, s, tokens = setup()
    seed(s, "anna", "Kurze Antworten.", "Termine mit Wochentag.", "Du statt Sie.")
    seed(s, "ben", "Bens Eintrag.")
    page = items(c, tokens.token(sub="anna"))
    texts = [i["fields"]["text"] for i in page["items"]]
    assert texts == ["Kurze Antworten.", "Termine mit Wochentag.", "Du statt Sie."]
    first = page["items"][0]
    assert first["state"] == "active"
    assert first["operations"] == ["update", "delete"]
    origin = first["fields"]["origin"]
    assert origin["source"] == {"kind": "conversation"}
    assert origin["created_by"] == "person"
    assert origin["created_at"].endswith("Z")
    assert first["fields"]["label"] == "persoenlich"
    assert (
        first["fields"]["expires"]
        == datetime.fromtimestamp(NOW + 400 * 86400, UTC).date().isoformat()
    )
    assert page["next_page_token"] is None
    assert r'"' in page["etag"]
    # Ben sees only his own entry; the read names the count of the collection.
    assert [i["fields"]["text"] for i in items(c, tokens.token(sub="ben"))["items"]] == [
        "Bens Eintrag."
    ]
    read = c.get(BASE, headers=h(tokens.token(sub="anna"))).json()
    assert read["groups"]["memory_entries"]["count"] == 3
    assert read["groups"]["memory_entries"]["etag"] == page["etag"]


@pytest.mark.req("FA-52")
def test_items_are_paged_and_searched_within_the_own_entries() -> None:
    c, s, tokens = setup()
    seed(s, "anna", *(f"Eintrag {n}" for n in range(5)))
    seed(s, "ben", "Eintrag von Ben")
    t = tokens.token(sub="anna")
    first = c.get(f"{ITEMS}?limit=2", headers=h(t)).json()
    assert len(first["items"]) == 2
    rest = c.get(f"{ITEMS}?limit=10&page_token={first['next_page_token']}", headers=h(t)).json()
    assert len(rest["items"]) == 3 and rest["next_page_token"] is None
    found = c.get(f"{ITEMS}?q=Ben", headers=h(t)).json()
    assert found["items"] == []
    for query in ("limit=0", "limit=101", "q=x", "page_token=!!", "person=ben"):
        r = c.get(f"{ITEMS}?{query}", headers=h(t))
        assert r.status_code == 400, query
        assert r.json()["code"] == "malformed_request"


@pytest.mark.req("FA-52")
def test_a_correction_keeps_the_origin_is_logged_without_content_and_refuses_a_stale_etag() -> None:
    """ASS-08-A2."""
    c, s, tokens = setup()
    rows = audit_rows(s)
    (eid,) = seed(s, "anna", "Kurze Antworten.")
    t = tokens.token(sub="anna")
    item = items(c, t)["items"][0]
    path = f"{ITEMS}/{eid}/update"
    r = c.post(
        path,
        headers=h(t, **{"If-Match": item["etag"], "Idempotency-Key": key()}),
        json={"text": "Ausführliche Antworten."},
    )
    assert r.status_code == 200, r.text
    changed = r.json()["item"]
    assert changed["fields"]["text"] == "Ausführliche Antworten."
    assert changed["fields"]["origin"] == item["fields"]["origin"]
    assert changed["etag"] != item["etag"]
    assert r.headers["cache-control"] == "no-store"
    # After a reload the new content is there.
    assert items(c, t)["items"][0]["fields"]["text"] == "Ausführliche Antworten."
    # The row goes into the outbox with the change itself (ADR 0051).
    assert isinstance(s.shared, MemoryShared)
    rows = [*rows, *s.shared.outbox]
    (row,) = [x for x in rows if x.get("operation") == "me_memory_update"]
    assert row["effect"] == "write"
    assert row["object_ref"] == {"type": "memory_entry", "id": str(eid)}
    assert "Antworten" not in json.dumps(rows)
    # A second change with the old version is refused and changes nothing.
    stale = c.post(
        path,
        headers=h(t, **{"If-Match": item["etag"], "Idempotency-Key": key()}),
        json={"text": "Gar keine Antworten."},
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "stale"
    assert stale.json()["etag"] == changed["etag"]
    assert items(c, t)["items"][0]["fields"]["text"] == "Ausführliche Antworten."


@pytest.mark.req("FA-52")
@pytest.mark.parametrize("backend", ["assist-db", "process"])
def test_correcting_a_silently_learned_entry_keeps_its_origin_and_expiry(backend: str) -> None:
    """ASS-08-A2 and ADR 0043 point 5: origin, label, purpose and expiry stay."""
    c, s, tokens = setup()
    learned = entry("anna", "Termine lieber vormittags.", confirmed=False, derived=True)
    learned = replace(learned, expires_at=NOW + 7 * 86400)
    if backend == "process":
        s.shared = None
        eid = s.memory.add(learned)
    else:
        import asyncio  # noqa: PLC0415

        assert s.shared is not None
        eid = asyncio.run(s.shared.remember(learned))
    t = tokens.token(sub="anna")
    item = items(c, t)["items"][0]
    assert item["fields"]["origin"]["created_by"] == "assistant"
    r = c.post(
        f"{ITEMS}/{eid}/update",
        headers=h(t, **{"If-Match": item["etag"], "Idempotency-Key": key()}),
        json={"text": "Termine lieber nachmittags."},
    )
    assert r.status_code == 200, r.text
    changed = r.json()["item"]
    assert changed["fields"]["text"] == "Termine lieber nachmittags."
    assert changed["fields"]["origin"] == item["fields"]["origin"]
    assert changed["fields"]["label"] == item["fields"]["label"]
    assert changed["fields"]["expires"] == item["fields"]["expires"]
    after = items(c, t)["items"][0]["fields"]
    assert after["origin"] == item["fields"]["origin"]
    assert after["expires"] == item["fields"]["expires"]


@pytest.mark.req("FA-52")
def test_a_correction_in_the_process_refuses_a_deleted_entry() -> None:
    """Like `memory_correct`: an entry in the state deleted is not corrected."""
    from app.core.memory import DELETED  # noqa: PLC0415
    from app.core.memory_store import MemoryStore  # noqa: PLC0415

    s = MemoryStore()
    eid = s.add(entry("anna", "Alt.", state=DELETED))
    assert not s.correct("anna", eid, "Alt.", "Neu.")
    assert not s.correct("ben", eid, "Alt.", "Neu.")
    kept = s.add(entry("anna", "Alt.", derived=True, confirmed=False))
    before = dict(s.view("anna"))[kept]
    assert s.correct("anna", kept, "Alt.", "Neu.")
    assert not s.correct("anna", kept, "Alt.", "Anders.")
    after = dict(s.view("anna"))[kept]
    assert after == replace(before, content="Neu.", confirmed=True)


@pytest.mark.req("FA-52")
def test_a_correction_is_checked_like_a_new_entry() -> None:
    c, s, tokens = setup()
    (eid,) = seed(s, "anna", "Kurze Antworten.")
    t = tokens.token(sub="anna")
    etag = items(c, t)["items"][0]["etag"]

    def update(body: object) -> Any:
        return c.post(
            f"{ITEMS}/{eid}/update",
            headers=h(t, **{"If-Match": etag, "Idempotency-Key": key()}),
            json=body,
        )

    cases: list[tuple[object, set[tuple[str, str]]]] = [
        ({"text": "x" * 2001}, {("/text", "too_long")}),
        ({"text": "   "}, {("/text", "required")}),
        ({"text": 3}, {("/text", "wrong_type")}),
        ({"text": "Ich war beim Arzt."}, {("/text", "not_allowed")}),
        ({"text": "ok", "origin": {}}, {("/origin", "read_only")}),
        ({"text": "ok", "label": "oeffentlich"}, {("/label", "read_only")}),
        ({"text": "ok", "owner": "ben"}, {("/owner", "unknown_key")}),
    ]
    for body, expected in cases:
        r = update(body)
        assert r.status_code == 422, body
        got = {(e["pointer"], e["code"]) for e in r.json()["errors"]}
        assert got == expected, body
    assert update([1]).status_code == 400
    assert items(c, t)["items"][0]["fields"]["text"] == "Kurze Antworten."


@pytest.mark.req("FA-52", "DS-06")
def test_another_persons_entry_answers_like_one_that_does_not_exist() -> None:
    c, s, tokens = setup()
    (bens,) = seed(s, "ben", "Bens Eintrag.")
    seed(s, "anna", "Annas Eintrag.")
    t = tokens.token(sub="anna")
    for op, body in (("update", {"text": "von Anna"}), ("delete", None)):
        r = c.post(
            f"{ITEMS}/{bens}/{op}",
            headers=h(t, **{"If-Match": '"x"', "Idempotency-Key": key()}),
            json=body,
        )
        assert r.status_code == 404, op
        assert r.json()["code"] == "unknown_item"
    assert items(c, tokens.token(sub="ben"))["items"][0]["fields"]["text"] == "Bens Eintrag."
    unknown = c.post(
        f"{ITEMS}/{bens}/end",
        headers=h(t, **{"If-Match": '"x"', "Idempotency-Key": key()}),
    )
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "unknown_operation"


@pytest.mark.req("FA-52")
def test_a_deleted_entry_leaves_no_content_and_is_journalled_without_it() -> None:
    """ASS-08-A3: the entry is gone at once; the deletion log keeps id and reason only."""
    c, s, tokens = setup()
    rows = audit_rows(s)
    eid, _ = seed(s, "anna", f"Projekt {MARK} ist geheim.", "Kurze Antworten.")
    t = tokens.token(sub="anna")
    etag = next(i["etag"] for i in items(c, t)["items"] if i["id"] == str(eid))
    r = c.post(
        f"{ITEMS}/{eid}/delete", headers=h(t, **{"If-Match": etag, "Idempotency-Key": key()})
    )
    assert r.status_code == 200, r.text
    receipt = r.json()
    assert receipt["deleted"] == 1
    assert receipt["receipt_id"] and receipt["operation_id"]
    shared = s.shared
    assert isinstance(shared, MemoryShared)
    assert MARK not in repr(shared._memory)  # noqa: SLF001 - no row keeps the content
    assert [(d.entry_id, d.owner, d.reason) for d in shared.deletions] == [(eid, "anna", "person")]
    (journal,) = [j for j in shared.me_journal if j[1] == "memory.deleted"]
    assert journal[2]["receipt"] == receipt["receipt_id"]
    rows = [*rows, *shared.outbox]
    assert MARK not in json.dumps([*rows, *map(list, shared.me_journal)])
    (row,) = [x for x in rows if x.get("operation") == "me_memory_delete"]
    assert row["effect"] == "delete"
    # The next turn no longer has it: the core reads the same store.
    assert [e.content for _, e in asyncio_run(shared.memory("anna"))] == ["Kurze Antworten."]


def asyncio_run(coro: Any) -> Any:
    import asyncio  # noqa: PLC0415

    return asyncio.run(coro)


@pytest.mark.req("FA-52")
def test_delete_all_needs_a_fresh_sign_in_and_answers_the_same_receipt_on_a_repeat() -> None:
    c, s, tokens = setup()
    seed(s, "anna", "Eins.", "Zwei.")
    seed(s, "ben", "Bens.")
    path = f"{BASE}/memory_entries/delete_all"
    etag = items(c, tokens.token(sub="anna"))["etag"]
    old = tokens.token(sub="anna", auth_age=600)
    r = c.post(path, headers=h(old, **{"If-Match": etag, "Idempotency-Key": key()}))
    assert r.status_code == 403
    assert r.json() == {"status": 403, "code": "step_up_required", "max_age": 300}
    assert r.headers["content-type"].startswith("application/problem+json")
    fresh = tokens.token(sub="anna", auth_age=0)
    k = key()
    first = c.post(path, headers=h(fresh, **{"If-Match": etag, "Idempotency-Key": k}))
    assert first.status_code == 200, first.text
    assert first.json()["deleted"] == 2
    again = c.post(path, headers=h(fresh, **{"If-Match": etag, "Idempotency-Key": k}))
    assert (again.status_code, again.json()) == (200, first.json())
    assert items(c, fresh)["items"] == []
    assert len(items(c, tokens.token(sub="ben"))["items"]) == 1
    assert c.post(path, headers=h(fresh, **{"Idempotency-Key": key()})).status_code == 428


@pytest.mark.req("FA-52", "DS-08")
def test_deleting_everything_needs_a_fresh_sign_in_and_empties_overview_and_export() -> None:
    """ASS-08-A4: memory, reminders and the conversation, each with a receipt."""
    c, s, tokens = setup()
    seed(s, "anna", "Eins.", "Zwei.")
    asyncio_run(
        s.reminders.create(
            "anna", "Blumen gießen", datetime.now(UTC) + timedelta(days=1), "UTC", max_active=5
        )
    )
    asyncio_run(s.chat.add("anna", "person", "Hallo", "k1"))
    asyncio_run(s.chat.add("anna", "assistant", "Hallo Anna", "k2"))
    old = tokens.token(sub="anna", auth_age=900)
    for category in ("memory", "reminders", "conversations"):
        r = c.post(f"{BASE}/data/{category}/erase", headers=h(old, **{"Idempotency-Key": key()}))
        assert r.status_code == 403, category
        assert r.json()["code"] == "step_up_required"
    assert c.get(f"{BASE}/data/export", headers=h(old)).status_code == 403
    fresh = tokens.token(sub="anna", auth_age=5)
    deleted = {}
    for category in ("memory", "reminders", "conversations"):
        r = c.post(
            f"{BASE}/data/{category}/erase", headers=h(fresh, **{"Idempotency-Key": key()}), json={}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["mode"], body["state"]) == ("self", "done")
        deleted[category] = body["deleted"]
    assert deleted == {"memory": 2, "reminders": 1, "conversations": 2}
    summary = c.get(f"{BASE}/data/summary", headers=h(fresh)).json()
    counts = {k["id"]: k["count"] for k in summary["categories"]}
    assert counts["memory"] == counts["reminders"] == counts["conversations"] == 0
    tables = c.get(f"{BASE}/data/export", headers=h(fresh)).json()["tables"]
    assert tables["memory_entries"] == tables["reminders"] == tables["web_chat_lines"] == []


# -- ASS-09 ------------------------------------------------------------------------


@pytest.mark.req("DS-08")
def test_the_summary_counts_what_the_export_holds() -> None:
    """ASS-09-A1: the counts of the summary equal the rows of the export."""
    c, s, tokens = setup()
    seed(s, "anna", "Eins.", "Zwei.")
    for n in range(2):
        asyncio_run(
            s.reminders.create(
                "anna", f"R{n}", datetime.now(UTC) + timedelta(days=1), "UTC", max_active=5
            )
        )
    for n in range(10):
        asyncio_run(s.chat.add("anna", "person", f"Zeile {n}", f"k{n}"))
    t = tokens.token(sub="anna", auth_age=0)
    summary = c.get(f"{BASE}/data/summary", headers=h(t))
    assert summary.status_code == 200
    assert summary.headers["cache-control"] == "no-store"
    body = summary.json()
    assert body["contract"] == 2
    counts = {k["id"]: k["count"] for k in body["categories"]}
    exported = c.get(f"{BASE}/data/export", headers=h(t))
    assert exported.status_code == 200
    assert exported.headers["cache-control"] == "no-store"
    tables = exported.json()["tables"]
    assert counts["memory"] == len(tables["memory_entries"]) == 2
    assert counts["reminders"] == len(tables["reminders"]) == 2
    assert counts["conversations"] == len(tables["web_chat_lines"]) == 10
    assert "Eins." not in summary.text
    for category in body["categories"]:
        assert set(category) >= {"id", "title", "count", "purpose", "retention"}


@pytest.mark.req("DS-08")
def test_the_export_holds_only_the_callers_data_and_takes_no_person() -> None:
    """ASS-09-A2 and A3: ben gets nothing of anna; no parameter names another person."""
    c, s, tokens = setup()
    seed(s, "anna", "Annas Eintrag.")
    ben = tokens.token(sub="ben", auth_age=0)
    r = c.get(f"{BASE}/data/export", headers=h(ben))
    assert r.status_code == 200
    assert "Annas" not in r.text and r.json()["person"] == "ben"
    for query in ("person=anna", "sub=anna", "owner=anna"):
        refused = c.get(f"{BASE}/data/export?{query}", headers=h(ben))
        assert refused.status_code == 400, query
        assert "Annas" not in refused.text
    # Administration without the member role: no route of the area answers.
    tokens.callers["t-ada"] = Caller("ada", frozenset({"assist-admin"}), auth_time=NOW)
    for path in (BASE, f"{BASE}/data/export", f"{BASE}/data/summary", ITEMS):
        r = c.get(path, headers=h("t-ada"))
        assert r.status_code == 403, path
        assert r.json()["code"] == "forbidden"


@pytest.mark.req("FA-77")
def test_errors_of_the_area_are_problem_documents_without_caching() -> None:
    c, _, tokens = setup()
    r = c.get(BASE)
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.headers["cache-control"] == "no-store"
    assert r.json()["code"] == "unauthorized"
    t = tokens.token(sub="anna")
    missing = c.request(
        "PUT", f"{BASE}/nothing", headers=h(t, **{"If-Match": '"x"', "Idempotency-Key": key()})
    )
    assert missing.status_code == 404 and missing.json()["code"] == "unknown_group"
    collection = c.request(
        "PUT",
        f"{BASE}/memory_entries",
        headers=h(t, **{"If-Match": '"x"', "Idempotency-Key": key()}),
        json={},
    )
    assert collection.status_code == 405 and collection.json()["code"] == "not_allowed_now"


@pytest.mark.req("FA-77")
def test_a_room_entry_is_listed_with_its_label_but_not_as_personal() -> None:
    c, s, tokens = setup()
    assert s.shared is not None
    asyncio_run(
        s.shared.remember(entry("anna", "Im Projektraum gilt Du.", label=ROOM, label_room="!r:x"))
    )
    (item,) = items(c, tokens.token(sub="anna"))["items"]
    assert item["fields"]["label"] == "raum"


# -- ASS-08-A6 ---------------------------------------------------------------------


@pytest.mark.req("FA-52")
def test_the_assistant_keeps_no_second_list_of_the_entries() -> None:
    """ASS-08-A6: the transparency page links to the personal area instead of a list."""
    c, s, tokens = setup(me_url="https://me.example.test/")
    seed(s, "anna", f"Projekt {MARK}.")
    page = c.get("/transparency", headers=h(tokens.token(sub="anna")))
    assert page.status_code == 200
    assert MARK not in page.text
    assert "/transparency/forget" not in page.text
    assert 'href="https://me.example.test/memory"' in page.text
    forget = c.post("/transparency/forget", headers=h(tokens.token(sub="anna")))
    assert forget.status_code in (404, 405)
