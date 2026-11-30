"""Contract routes of the personal settings area (FA-77, DS-07, DS-08, SE-21, SE-56).

The area of the platform reads every group with its values, its version and
what the module narrows at runtime, and writes one group at a time with the
version it read. Checked with a stand-in token verifier and a stand-in for the
export of assist-db, not against a live identity service or database.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation

from .asgi import Client

BASE = "/api/v1/me/personal-settings"
USER = frozenset({"assist-member"})
NOW = int(time.time())
TOKENS = {
    "t-anna": Caller("anna", USER),
    "t-anna-fresh": Caller("anna", USER, auth_time=NOW),
    "t-anna-old": Caller("anna", USER, auth_time=NOW - 3600),
    "t-ben": Caller("ben", USER),
    "t-admin": Caller("erik", frozenset({"assist-admin"})),
}


def client(state: Installation | None = None) -> tuple[Client, Installation]:
    s = state or Installation()
    return Client(create_app(s, StaticVerifier(TOKENS))), s


def h(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


def read(c: Client, token: str = "t-anna") -> dict[str, Any]:
    r = c.get(BASE, headers=h(token))
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def put(c: Client, group: str, values: dict[str, Any], *, token: str = "t-anna") -> Any:
    etag = read(c, token)["groups"][group]["etag"]
    return c.request("PUT", f"{BASE}/{group}", headers=h(token, **{"If-Match": etag}), json=values)


@pytest.mark.req("FA-77", "DS-07", "SE-21")
def test_the_area_reads_every_group_with_values_version_and_runtime() -> None:
    c, _ = client()
    body = read(c)
    assert body["contract"] == 1
    groups = body["groups"]
    assert set(groups) == {"assistant", "channels", "approvals", "memory", "sharing"}
    for group in groups.values():
        assert set(group) == {"values", "etag", "runtime"}
        assert group["etag"].startswith('"') and group["etag"].endswith('"')
    assert groups["assistant"]["values"]["assistant_name"] == "Fido"
    approvals = groups["approvals"]
    # Only levels within the ceiling are offered; forbidden kinds are no setting at all.
    # Runtime options are objects with the value in its declared type (integers).
    assert approvals["runtime"]["options"]["mail_send_external"] == [{"value": 0}, {"value": 1}]
    assert approvals["runtime"]["options"]["mail_mark"] == [{"value": v} for v in (0, 1, 2)]
    assert "payment_execute" not in approvals["values"]
    assert "mail_read" not in approvals["values"]
    # The organisation has not released the attentive mode (DS-07).
    channels = groups["channels"]["runtime"]["options"]
    assert channels["attentive_mode"] == [{"value": False}]
    assert channels["group_mode"] == [{"value": "addressed_only"}]
    assert groups["memory"]["values"] == {"learning_mode": "ask"}


@pytest.mark.req("FA-77")
def test_a_group_is_replaced_whole_only_with_the_version_it_was_read_in() -> None:
    c, s = client()
    first = read(c)["groups"]["assistant"]
    values = {**first["values"], "tone": "brief", "assistant_name": "Mira"}
    r = c.request(
        "PUT", f"{BASE}/assistant", headers=h("t-anna", **{"If-Match": first["etag"]}), json=values
    )
    assert r.status_code == 200, r.text
    assert r.json()["values"]["tone"] == "brief"
    assert r.headers["ETag"] == r.json()["etag"] != first["etag"]
    assert s.chain.entries[-1].kind == "settings.changed"
    # The existing routes and the page see the same values.
    legacy = c.get("/api/v1/me/settings", headers=h("t-anna")).json()
    assert legacy["tone"] == "brief" and legacy["assistant_name"] == "Mira"
    # A second tab still holds the old version: nothing is overwritten.
    stale = c.request(
        "PUT",
        f"{BASE}/assistant",
        headers=h("t-anna", **{"If-Match": first["etag"]}),
        json={**values, "tone": "friendly"},
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "ASSIST-SETTINGS-STALE"
    assert stale.json()["contract_code"] == "stale"
    assert stale.headers["ETag"] == r.json()["etag"]
    missing = c.request("PUT", f"{BASE}/assistant", headers=h("t-anna"), json=values)
    assert missing.status_code == 428
    assert missing.json()["code"] == "ASSIST-SETTINGS-IF-MATCH"
    assert missing.json()["contract_code"] == "precondition_required"
    assert s.settings["anna"]["tone"] == "brief"
    unknown = c.request(
        "PUT", f"{BASE}/nothing", headers=h("t-anna", **{"If-Match": '"x"'}), json={}
    )
    assert unknown.status_code == 404
    assert unknown.json()["contract_code"] == "unknown_group"


@pytest.mark.req("FA-77", "DS-07", "SE-21")
def test_values_outside_the_declaration_or_the_runtime_are_refused_per_field() -> None:
    c, s = client()
    before = len(s.chain.entries)
    approvals = read(c)["groups"]["approvals"]["values"]
    r = put(c, "approvals", {**approvals, "mail_send_external": 3}, token="t-anna-fresh")
    assert r.status_code == 422
    assert r.json()["code"] == "ASSIST-SETTINGS-INVALID"
    assert r.json()["contract_code"] == "invalid"
    assert r.json()["errors"] == [
        {
            "pointer": "/mail_send_external",
            "code": "not_allowed",
            "module_code": "ASSIST-LEVEL-ABOVE-CEILING",
            "message": "This level is above the ceiling set by your organisation.",
        }
    ]
    channels = read(c)["groups"]["channels"]["values"]
    r = put(c, "channels", {**channels, "attentive_mode": True})
    assert r.status_code == 422
    assert [e["pointer"] for e in r.json()["errors"]] == ["/attentive_mode"]
    assert r.json()["errors"][0]["code"] == "not_an_option"
    assert r.json()["errors"][0]["module_code"] == "ASSIST-SETTINGS-NOT-OFFERED"
    r = put(c, "memory", {})
    assert r.json()["errors"][0] == {
        "pointer": "/learning_mode",
        "code": "required",
        "module_code": "ASSIST-SETTINGS-MISSING",
        "message": "This setting is missing.",
    }
    r = put(c, "approvals", {**approvals, "payment_execute": 1})
    assert {e["code"] for e in r.json()["errors"]} == {"unknown_key"}
    r = put(c, "memory", {"learning_mode": "always"})
    assert r.json()["errors"][0]["code"] == "not_an_option"
    r = put(c, "memory", {"learning_mode": 1})
    assert r.json()["errors"][0]["code"] == "wrong_type"
    r = put(c, "approvals", {**approvals, "mail_mark": True}, token="t-anna-fresh")
    assert r.json()["errors"][0]["code"] == "wrong_type"
    assistant = read(c)["groups"]["assistant"]["values"]
    r = put(c, "assistant", {**assistant, "assistant_name": "x" * 25})
    assert r.json()["errors"][0]["code"] == "too_long"
    r = put(c, "assistant", {**assistant, "assistant_name": "a_b"})
    assert r.json()["errors"][0]["code"] == "not_allowed"
    r = c.request(
        "PUT",
        f"{BASE}/memory",
        headers=h("t-anna", **{"If-Match": read(c)["groups"]["memory"]["etag"]}),
        content=b"[1]",
    )
    assert r.status_code == 400
    assert r.json()["code"] == "ASSIST-API-INVALID"
    assert r.json()["contract_code"] == "malformed_request"
    german = c.request(
        "PUT",
        f"{BASE}/memory",
        headers=h(
            "t-anna",
            **{"If-Match": read(c)["groups"]["memory"]["etag"], "Accept-Language": "de"},
        ),
        json={},
    )
    assert german.json()["errors"][0]["message"] == "Diese Einstellung fehlt."
    assert len(s.chain.entries) == before


@pytest.mark.req("FA-77", "SE-21")
def test_widening_a_sensitive_group_needs_a_fresh_sign_in() -> None:
    c, s = client()
    approvals = read(c)["groups"]["approvals"]["values"]
    assert approvals["mail_mark"] == 2
    # Narrowing never waits for a sign-in.
    r = put(c, "approvals", {**approvals, "mail_mark": 0}, token="t-anna-old")
    assert r.status_code == 200, r.text
    for token in ("t-anna", "t-anna-old"):
        r = put(c, "approvals", {**approvals, "mail_mark": 2}, token=token)
        assert r.status_code == 403
        assert r.json()["code"] == "step_up_required"
        assert r.json()["contract_code"] == "step_up_required"
        assert r.json()["max_age"] == 300
    assert s.settings["anna"]["levels"]["mail.mark"] == 0
    r = put(c, "approvals", {**approvals, "mail_mark": 2}, token="t-anna-fresh")
    assert r.status_code == 200
    assert s.settings["anna"]["levels"]["mail.mark"] == 2
    widening = (
        ("approvals", "approval_path", "chat"),
        ("memory", "learning_mode", "silent"),
        ("sharing", "disclose_to_assistants", "details"),
    )
    for group, key, value in widening:
        values = read(c)["groups"][group]["values"]
        r = put(c, group, {**values, key: value}, token="t-anna-old")
        assert r.status_code == 403, (group, key)
        r = put(c, group, {**values, key: value}, token="t-anna-fresh")
        assert r.status_code == 200, (group, key)
    # A group without anything the guarantee set marks needs no fresh sign-in.
    values = read(c)["groups"]["assistant"]["values"]
    assert put(c, "assistant", {**values, "proactivity": "notify"}).status_code == 200


@pytest.mark.req("DS-06", "SE-56")
def test_the_person_comes_from_the_token_never_from_the_request() -> None:
    c, s = client()
    values = read(c)["groups"]["memory"]["values"]
    r = put(c, "memory", {**values, "learning_mode": "off"}, token="t-ben")
    assert r.status_code == 200
    assert read(c, "t-anna")["groups"]["memory"]["values"]["learning_mode"] == "ask"
    r = put(c, "memory", {**values, "person": "anna"}, token="t-ben")
    assert r.json()["errors"][0]["pointer"] == "/person"
    assert s.settings["anna"]["learning_mode"] == "ask"
    assert c.get(BASE).status_code == 401
    assert c.get(BASE).json()["contract_code"] == "unauthorized"
    assert c.get(BASE, headers=h("t-admin")).status_code == 403
    assert c.get(BASE, headers=h("t-admin")).json()["contract_code"] == "forbidden"
    # Routes outside the contract keep their answers as they were.
    assert "contract_code" not in c.get("/api/v1/me/settings").json()
    for path in ("/api/v1/me/data/summary", "/api/v1/me/data/export"):
        assert c.get(path).status_code == 401
        assert c.get(path, headers=h("t-admin")).status_code == 403


class Exporter:
    def __init__(self) -> None:
        self.asked: list[str] = []

    async def __call__(self, person: str) -> dict[str, Any]:
        self.asked.append(person)
        return {
            "person": person,
            "tables": {
                "memory_entries": [{"owner": person, "content": "Kaffee schwarz"}],
                "governance": [{"action": "settings.changed"}, {"action": "flow.notice"}],
                "person_settings": [],
            },
        }


@pytest.mark.req("DS-08", "DS-06")
def test_the_person_sees_what_is_kept_by_category_and_exports_it_themselves() -> None:
    exporter = Exporter()
    c, _ = client(Installation(exporter=exporter))
    r = c.get("/api/v1/me/data/summary", headers=h("t-anna"))
    assert r.status_code == 200
    assert r.json() == {
        "contract": 1,
        "categories": [
            {
                "id": "governance",
                "title": {"de": "Protokoll der Aktionen", "en": "Log of actions"},
                "count": 2,
            },
            {
                "id": "memory_entries",
                "title": {"de": "Gedächtnis von Assistant", "en": "Memory of the assistant"},
                "count": 1,
            },
            {
                "id": "person_settings",
                "title": {"de": "Einstellungen", "en": "Settings"},
                "count": 0,
            },
        ],
        "erasure": "request",
    }
    assert "Kaffee" not in r.text
    assert r.headers["Cache-Control"] == "no-store"
    r = c.get("/api/v1/me/data/export", headers=h("t-ben"))
    assert r.status_code == 200
    assert r.json()["person"] == "ben"
    assert r.json()["tables"]["memory_entries"][0]["content"] == "Kaffee schwarz"
    assert r.headers["Cache-Control"] == "no-store"
    assert exporter.asked == ["anna", "ben"]
    c, _ = client()
    r = c.get("/api/v1/me/data/export", headers=h("t-anna"))
    assert r.status_code == 503
    assert r.json()["code"] == "ASSIST-DATA-UNAVAILABLE"


@pytest.mark.req("FA-77", "AR-18")
def test_the_settings_page_links_to_the_area_only_when_it_is_set() -> None:
    cookie = {"Authorization": "Bearer t-anna", "Cookie": "assist_csrf=c1", "Accept-Language": "de"}
    c, _ = client(Installation(me_url="https://me.example.org/"))
    r = c.get("/settings", headers=cookie)
    assert r.status_code == 200
    assert 'href="https://me.example.org/"' in r.text
    assert "Alle Ihre Einstellungen der Plattform an einem Ort: in Mein Bereich." in r.text
    c, _ = client()
    r = c.get("/settings", headers=cookie)
    assert "me.example.org" not in r.text
    assert "Alle persönlichen Einstellungen der Plattform" not in r.text
