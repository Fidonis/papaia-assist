"""No query, view or output shows what single persons do to others (DS-06)."""

from __future__ import annotations

import pytest

from app.api.operations import OPERATIONS
from app.core.aggregate import MIN_GROUP, aggregate

from .test_api import client, h


@pytest.mark.req("DS-06")
@pytest.mark.sector("E-22", "H-12")
def test_no_operation_returns_activity_of_a_person_to_others() -> None:
    c, s = client()
    gid = s.grants.grant("anna", "mail", b"x", session_of="anna")
    s.grants.use(gid, person="anna", target="mail", day="2026-11-17")
    c.patch("/api/v1/me/settings", headers=h("t-anna"), json={"learning_mode": "off"})
    marks = (gid, "grant.used", "2026-11-17")
    for op in OPERATIONS:
        if op.method != "GET" or "{" in op.path:
            continue
        for token in ("t-admin", "t-ben"):
            r = c.get(op.path, headers=h(token))
            assert not any(m in r.text for m in marks), (op.name, token)
    assert all(op.path.startswith("/api/v1/me/") for op in OPERATIONS if op.role == "assist-member")
    assert c.get("/api/v1/me/settings", headers=h("t-ben")).json()["learning_mode"] != "off"


@pytest.mark.req("DS-06")
def test_figures_are_aggregated_with_a_minimum_group() -> None:
    small = {f"p{i}": 3 for i in range(MIN_GROUP - 1)}
    assert aggregate(small) is None
    big = {f"p{i}": i for i in range(MIN_GROUP)}
    out = aggregate(big)
    assert out is not None and set(out) == {"count", "sum", "mean"}
    assert out["count"] == MIN_GROUP
