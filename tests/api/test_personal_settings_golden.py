"""Recorded answers of the contract routes for the personal settings area (FA-77, DS-08).

The area replays these files in its own tests, so a change of shape here breaks a
test there. Every answer comes from the real routes over the test app, with a
stand-in token verifier and a stand-in export of assist-db; not from a live
system. `ASSIST_UPDATE_GOLDEN=1` writes the files again; otherwise a difference
fails. The placeholders are described in tests/golden/personal-settings/README.md.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.api.app import create_app
from app.api.auth import Caller
from app.api.state import Installation

from .asgi import Client
from .signed_in import Aged, AgedVerifier

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "personal-settings"
UPDATE = os.environ.get("ASSIST_UPDATE_GOLDEN") == "1"
BASE = "/api/v1/me/personal-settings"
USER = frozenset({"assist-member"})
PERSON = "4c0a5b1e-0000-4000-8000-000000000001"
TOKENS: dict[str, Caller | Aged] = {
    "t-person": Caller(PERSON, USER),
    "t-person-fresh": Aged(Caller(PERSON, USER)),
}
HEADERS = ("content-type", "cache-control", "etag")


async def _export(person: str) -> dict[str, Any]:
    return {
        "person": person,
        "tables": {
            "memory_entries": [{"owner": person, "content": "prefers short answers"}],
            "governance": [{"action": "settings.changed"}],
            "person_settings": [{"person": person}],
        },
    }


def _record(
    c: Client,
    method: str,
    path: str,
    *,
    token: str = "t-person",
    if_match: str | None = None,
    body: Any = None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"}
    request: dict[str, Any] = {"method": method, "path": path, "headers": {}}
    if if_match is not None:
        headers["If-Match"] = if_match
        request["headers"]["If-Match"] = if_match
    kw: dict[str, Any] = {"headers": headers}
    if body is not None:
        kw["json"] = body
        request["body"] = body
    r: httpx.Response = c.request(method, path, **kw)
    return {
        "request": request,
        "status": r.status_code,
        "headers": {k: r.headers[k] for k in HEADERS if k in r.headers},
        "body": r.json(),
    }


def _answers() -> dict[str, dict[str, Any]]:
    c = Client(create_app(Installation(exporter=_export), AgedVerifier(TOKENS)))
    get = _record(c, "GET", BASE)
    groups = get["body"]["groups"]
    assistant = groups["assistant"]
    approvals = groups["approvals"]
    put_200 = _record(
        c,
        "PUT",
        f"{BASE}/assistant",
        if_match=assistant["etag"],
        body={**assistant["values"], "tone": "brief"},
    )
    current = put_200["body"]["etag"]
    put_412 = _record(
        c,
        "PUT",
        f"{BASE}/assistant",
        if_match=assistant["etag"],
        body={**assistant["values"], "tone": "friendly"},
    )
    put_428 = _record(c, "PUT", f"{BASE}/assistant", body=put_200["body"]["values"])
    put_422 = _record(
        c,
        "PUT",
        f"{BASE}/assistant",
        if_match=current,
        body={**put_200["body"]["values"], "tone": "loud", "person": "someone"},
    )
    widened = {**approvals["values"], "approval_path": "chat"}
    put_403 = _record(c, "PUT", f"{BASE}/approvals", if_match=approvals["etag"], body=widened)
    summary = _record(c, "GET", "/api/v1/me/data/summary")
    # Contract version 2, the one the area speaks: purpose and retention per category.
    summary_v2 = _record(c, "GET", "/api/v2/me/data/summary")
    return {
        "get.json": get,
        "put-200.json": put_200,
        "put-412.json": put_412,
        "put-428.json": put_428,
        "put-422.json": put_422,
        "put-403-step-up.json": put_403,
        "summary.json": summary,
        "v2-summary.json": summary_v2,
    }


@pytest.mark.req("FA-77", "DS-08")
def test_the_recorded_answers_of_the_contract_routes_are_current() -> None:
    answers = _answers()
    drift = []
    for name, answer in answers.items():
        text = json.dumps(answer, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        path = GOLDEN / name
        if UPDATE:
            path.write_text(text, encoding="utf-8")
        elif not path.is_file() or path.read_text(encoding="utf-8") != text:
            drift.append(name)
    assert not drift, f"answers changed: {drift}; review and run with ASSIST_UPDATE_GOLDEN=1"
    assert sorted(p.name for p in GOLDEN.glob("*.json")) == sorted(answers)


@pytest.mark.req("FA-77")
def test_the_recorded_answers_cover_every_contract_status() -> None:
    answers = _answers()
    statuses = {name: a["status"] for name, a in answers.items()}
    assert statuses == {
        "get.json": 200,
        "put-200.json": 200,
        "put-412.json": 412,
        "put-428.json": 428,
        "put-422.json": 422,
        "put-403-step-up.json": 403,
        "summary.json": 200,
        "v2-summary.json": 200,
    }
