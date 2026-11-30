"""The usage report of the administration (ASS-37-A1 to A3, A5; ADR 0056).

`ada` (administration) reads sums per period and function; a filter of fewer
than five persons is refused; no operation of any role and no part of the
OpenAPI document gives values per person; the metrics carry no person.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.operations import BY_NAME, OPERATIONS
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.core.usage import CONVERSATIONS, REMINDERS, TOOL_CALLS, MemoryUsage
from app.ops.metrics import Metrics, MetricsError

from .asgi import Client

PEOPLE = ("anna", "ben", "carla", "dirk", "emil", "frida")
NOW = dt.datetime(2026, 11, 23, 9, 0, tzinfo=dt.UTC)
DAY = dt.date(2026, 11, 17)
TOKENS = {
    "t-ada": Caller("ada", frozenset({"assist-admin"})),
    "t-both": Caller("ada", frozenset({"assist-admin", "assist-member"})),
    **{f"t-{p}": Caller(p, frozenset({"assist-member"})) for p in PEOPLE},
}


def _client() -> tuple[Client, Installation]:
    s = Installation(clock=lambda: NOW)
    assert isinstance(s.usage, MemoryUsage)
    for p in PEOPLE:
        asyncio.run(s.usage.record(DAY, CONVERSATIONS, "", p))
        asyncio.run(s.usage.record(DAY, TOOL_CALLS, "wiki/search_pages", p))
    for p in PEOPLE[:4]:
        asyncio.run(s.usage.record(DAY, TOOL_CALLS, "erp/stock", p))
    return Client(create_app(s, StaticVerifier(TOKENS))), s


def h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept-Language": "de"}


@pytest.mark.req("DS-06")
def test_ada_reads_sums_per_period_and_function_without_a_row_per_person() -> None:
    c, _ = _client()
    r = c.get("/api/v1/usage?from=2026-11-01&to=2026-11-22", headers=h("t-ada"))
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["rows"] == [
        {"period": "2026-11-17", "function": "conversations", "item": "", "count": 6},
        {"period": "2026-11-17", "function": "tool_calls", "item": "erp/stock", "count": "< 5"},
        {"period": "2026-11-17", "function": "tool_calls", "item": "wiki/search_pages", "count": 6},
    ]
    assert not any(p in r.text for p in PEOPLE)
    assert body["closed_until"] == "2026-11-22"


@pytest.mark.req("DS-06")
def test_an_open_day_or_month_is_refused() -> None:
    c, _ = _client()
    for query in ("to=2026-11-23", "per=month&to=2026-11-01"):
        r = c.get(f"/api/v1/usage?{query}", headers=h("t-ada"))
        assert r.status_code == 422, query
        assert r.json()["code"] == "ASSIST-API-INVALID"


@pytest.mark.req("DS-06")
def test_a_group_of_four_persons_is_refused_with_the_fixed_text() -> None:
    c, _ = _client()
    r = c.get("/api/v1/usage?function=tool_calls&item=erp/stock", headers=h("t-ada"))
    assert r.status_code == 422
    assert r.json() == {
        "code": "ASSIST-USAGE-TOO-FEW",
        "message": "Zu wenige Personen für eine Auswertung.",
    }


@pytest.mark.req("DS-06", "SE-56")
def test_only_the_administration_reads_the_report_and_every_parameter_is_checked() -> None:
    c, _ = _client()
    assert BY_NAME["usage_report"].role == "assist-admin"
    assert c.get("/api/v1/usage", headers=h("t-anna")).status_code == 403
    assert c.get("/api/v1/usage").status_code == 401
    for query in ("person=anna", "from=2026-11-01&from=2026-11-02", "sub=anna", "per=person"):
        r = c.get(f"/api/v1/usage?{query}", headers=h("t-ada"))
        assert r.status_code == 422, query
        assert r.json()["code"] == "ASSIST-API-INVALID"


@pytest.mark.req("DS-06")
def test_no_operation_of_any_role_gives_values_per_person() -> None:
    # ASS-37-A3: every GET of the table with every role and every parameter of the report.
    c, _ = _client()
    queries = [
        "",
        "?per=month",
        "?function=conversations",
        "?function=tool_calls&item=wiki/search_pages",
        f"?function={REMINDERS}",
    ]
    for op in OPERATIONS:
        if op.method != "GET" or "{" in op.path:
            continue
        for token in ("t-ada", "t-both", "t-carla"):
            for q in queries if op.name == "usage_report" else [""]:
                r = c.get(op.path + q, headers=h(token))
                others = [p for p in PEOPLE if p != TOKENS[token].subject]
                assert not any(p in r.text for p in others), (op.name, token, q)
    spec = c.get("/api/v1/openapi.json", headers=h("t-ada")).json()
    usage = spec["paths"]["/api/v1/usage"]["get"]
    names = {p["name"] for p in usage["parameters"]}
    assert names == {"from", "to", "per", "function", "item"}
    # No parameter names, selects or describes a person; the text says why.
    params = json.dumps(usage["parameters"]).lower()
    assert not any(w in params for w in ("person", "subject", "user", "sub"))
    assert "fewer than five different persons" in usage["description"]


@pytest.mark.req("DS-06", "OP-07")
def test_the_metrics_take_no_person_as_a_label() -> None:
    m = Metrics()
    for p in PEOPLE:
        with pytest.raises(MetricsError):
            m.refused(p)
    m.refused("ASSIST-USAGE-TOO-FEW")
    text = m.render(backlog=0)
    assert not any(p in text for p in PEOPLE)


@pytest.mark.req("DS-06", "SE-52")
def test_the_report_has_no_audit_reading_and_the_module_no_audit_route() -> None:
    # ASS-37-A5: the security log goes to papaia-audit only; the module reads none.
    c, s = _client()
    rows: list[dict[str, object]] = []
    s.audit = AuditLog(emit=rows.append)
    assert c.get("/api/v1/usage", headers=h("t-ada")).status_code == 200
    assert not any("audit" in o.path for o in OPERATIONS)
    # Reading sums writes nothing: no audit row and no content in the report.
    assert rows == []


@pytest.mark.req("DS-06")
def test_saving_a_reminder_counts_once_for_the_report() -> None:
    c, s = _client()
    r = c.post(
        "/api/v1/me/reminders",
        headers={**h("t-anna"), "Idempotency-Key": "k-1"},
        json={"text": "Zahnarzt anrufen", "when": "morgen um 9 Uhr"},
    )
    assert r.status_code == 201, r.text
    assert isinstance(s.usage, MemoryUsage)
    [cell] = [x for x in s.usage.daily.values() if x.function == REMINDERS]
    assert (cell.day, cell.count, cell.persons) == (NOW.date(), 1, 1)
