"""The effective emergency stop over REST (ASS-34, F-ASS-29) and the platform halt (PLT-61).

REST writes the stop where assist-core and assist-gate read it (the store of
assist-db, here a stand-in with the same contract); the chat window, the due
reminders and the core all ask the same stops and the platform's halt file.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.audit import validate_event
from papaia_kit.halt import HaltGuard

from app.api.app import create_app
from app.api.auth import Caller
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core.stops import StopTarget, wanted

from .asgi import Client
from .signed_in import Aged, AgedVerifier

NOW = int(time.time())
TOKENS: dict[str, Caller | Aged] = {
    "t-admin": Aged(Caller("erik", frozenset({"assist-admin"}))),
    "t-admin-stale": Aged(Caller("erik", frozenset({"assist-admin"})), 3600),
    "t-anna": Aged(Caller("anna", frozenset({"assist-member"}))),
    "t-anna-stale": Aged(Caller("anna", frozenset({"assist-member"})), 3600),
    "t-ben": Aged(Caller("ben", frozenset({"assist-member"}))),
}
SECRET = "whsec_" + "QkJC" * 8
ORG = {"scope": "installation", "value": "*"}
# The fixed stop notice of the chat window (ASS-34-A1).
STOPPED = 'data-as-code="ASSIST-STOPPED"'


class Store:
    """assist.stops as `app.db.stops.DbStopRegistry` keeps it, across restarts of assist-api."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], str] = {}

    async def set(self, scope: str, value: str, *, by: str) -> None:
        self.rows.setdefault((scope, value), by)

    async def lift(self, scope: str, value: str, *, by: str) -> None:
        self.rows.pop((scope, value), None)

    async def active(self) -> frozenset[tuple[str, str]]:
        return frozenset(self.rows)

    async def active_for(self, t: StopTarget) -> frozenset[str]:
        return frozenset(s for s, v in self.rows if (s, v) in wanted(t))


class Core:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def deliver(self, event: dict[str, Any]) -> bool:
        self.events.append(event)
        return True


def stack(store: Store | None = None, halt: HaltGuard | None = None) -> tuple[Client, Installation]:
    store = store or Store()
    rows: list[dict[str, Any]] = []
    s = Installation(
        chat=MemoryWebChat(),
        core=Core(),
        channel_secret=SECRET,
        stop_store=store,
        stored_stops=store.active_for,
        halt=halt,
        audit=AuditLog(emit=rows.append),
    )
    s.audit_rows = rows  # type: ignore[attr-defined]
    return Client(create_app(s, AgedVerifier(TOKENS))), s


def h(token: str, key: str = "") -> dict[str, str]:
    out = {"Authorization": f"Bearer {token}"}
    return {**out, "Idempotency-Key": key} if key else out


def say(c: Client, who: str, text: str = "Was steht an?") -> str:
    r = c.post(
        "/chat",
        headers={
            "Authorization": f"Bearer t-{who}",
            "Cookie": "assist_csrf=c1",
            "X-Assist-Fragment": "lines",
            "Accept-Language": "de",
        },
        data={"csrf": "c1", "text": text},
    )
    assert r.status_code == 200
    return r.text


def events(s: Installation) -> list[str]:
    return [e["data"]["sender_id"] for e in s.core.events]  # type: ignore[union-attr]


def rows(s: Installation) -> list[dict[str, Any]]:
    return s.audit_rows  # type: ignore[attr-defined, no-any-return]


@pytest.mark.req("FA-73", "NF-06")
def test_a_stop_of_the_organisation_set_over_rest_reaches_the_store_and_holds_the_window() -> None:
    # ASS-34-A1: ada (here erik) sets the stop for the organisation; anna sends.
    store = Store()
    c, s = stack(store)
    r = c.post("/api/v1/stops", headers=h("t-admin", "s1"), json=ORG)
    assert r.status_code == 201
    assert store.rows == {("installation", "*"): "erik"}
    html = say(c, "anna")
    assert events(s) == []
    assert STOPPED in html and "Assistant ist durch einen Not-Aus angehalten." in html
    assert s.chain.entries[-1].kind == "stop.set" and s.chain.entries[-1].actor == "erik"


@pytest.mark.req("FA-73", "NF-06")
def test_the_stop_holds_after_a_restart_of_assist_api() -> None:
    # ASS-34-A3: the stop lives in the store, not in the process.
    store = Store()
    c, _ = stack(store)
    c.post("/api/v1/stops", headers=h("t-admin", "s1"), json=ORG)
    again, s = stack(store)
    say(again, "anna")
    assert events(s) == []
    listed = again.get("/api/v1/stops", headers=h("t-admin")).json()
    assert listed == [{"scope": "installation", "value": "*"}]


@pytest.mark.req("FA-73", "NF-06")
def test_a_person_stops_only_her_own_assistant() -> None:
    # ASS-34-A4: anna stops her own; anna and ben send; ben is served.
    store = Store()
    c, s = stack(store)
    r = c.post("/api/v1/me/stop", headers=h("t-anna", "a1"), json={})
    assert r.status_code == 201 and r.json() == {"stopped": True}
    assert store.rows == {("person", "anna"): "anna"}
    say(c, "anna")
    say(c, "ben")
    assert events(s) == ["ben"]
    assert c.get("/api/v1/me/stop", headers=h("t-anna")).json() == {"stopped": True}
    assert c.get("/api/v1/me/stop", headers=h("t-ben")).json() == {"stopped": False}


@pytest.mark.req("FA-73", "NF-06")
def test_a_person_lifts_her_own_stop_only_after_a_fresh_sign_in() -> None:
    store = Store()
    c, s = stack(store)
    c.post("/api/v1/me/stop", headers=h("t-anna", "a1"), json={})
    stale = c.delete("/api/v1/me/stop", headers=h("t-anna-stale", "a2"))
    assert stale.status_code == 403 and stale.json()["code"] == "step_up_required"
    assert store.rows
    assert c.delete("/api/v1/me/stop", headers=h("t-anna", "a3")).status_code == 204
    assert store.rows == {}
    say(c, "anna")
    assert events(s) == ["anna"]


@pytest.mark.req("FA-73", "NF-06")
def test_ben_without_the_administration_role_cannot_stop_the_organisation() -> None:
    # ASS-34-A6: refused, and the refusal is in the protocol with person and time.
    store = Store()
    c, s = stack(store)
    r = c.post("/api/v1/stops", headers=h("t-ben", "b1"), json=ORG)
    assert r.status_code == 403 and store.rows == {}
    [row] = rows(s)
    assert row["sub"] == "ben" and row["result"] == "denied"
    assert row["operation"] == "stop_set" and row["error_code"] == "ASSIST-API-FORBIDDEN"
    assert row["time"].endswith("Z") and row["correlation_id"]


@pytest.mark.req("FA-73", "NF-06")
def test_setting_and_lifting_write_one_audit_row_each_with_person_and_time() -> None:
    store = Store()
    c, s = stack(store)
    c.post("/api/v1/stops", headers=h("t-admin", "s1"), json=ORG)
    r = c.delete("/api/v1/stops/installation/*", headers=h("t-admin", "s2"))
    assert r.status_code == 204 and store.rows == {}
    written = rows(s)
    assert [(w["operation"], w["effect"], w["sub"]) for w in written] == [
        ("stop_set", "write", "erik"),
        ("stop_lift", "delete", "erik"),
    ]
    for w in written:
        validate_event(w)
        assert w["result"] == "allowed" and w["time"].endswith("Z")
    assert written[0]["correlation_id"] != written[1]["correlation_id"]
    assert [e.kind for e in s.chain.entries] == ["stop.set", "stop.lifted"]


@pytest.mark.req("FA-73", "NF-06")
def test_lifting_the_stop_of_the_organisation_needs_a_fresh_sign_in() -> None:
    store = Store()
    c, _ = stack(store)
    c.post("/api/v1/stops", headers=h("t-admin", "s1"), json=ORG)
    r = c.delete("/api/v1/stops/installation/*", headers=h("t-admin-stale", "s2"))
    assert r.status_code == 403 and store.rows


@pytest.mark.req("FA-73", "NF-06")
def test_a_stop_set_in_the_store_by_another_process_can_be_lifted_here() -> None:
    store = Store()
    store.rows[("installation", "*")] = "dora"
    c, _ = stack(store)
    assert c.delete("/api/v1/stops/installation/*", headers=h("t-admin", "s2")).status_code == 204
    assert store.rows == {}


@pytest.mark.req("SE-24")
@pytest.mark.parametrize(
    "body",
    [
        {"scope": "installation", "value": "*", "extra": 1},
        {"scope": "everything", "value": "*"},
        {"scope": "installation", "value": ""},
        {"scope": "installation", "value": "x" * 201},
        {"scope": "installation", "value": "a\nb"},
        {"scope": "installation"},
    ],
)
def test_a_stop_body_outside_its_schema_is_refused(body: dict[str, Any]) -> None:
    store = Store()
    c, _ = stack(store)
    r = c.post("/api/v1/stops", headers=h("t-admin", "s1"), json=body)
    assert r.status_code == 422 and store.rows == {}


@pytest.mark.req("SE-24")
def test_the_own_stop_takes_no_fields() -> None:
    store = Store()
    c, _ = stack(store)
    r = c.post("/api/v1/me/stop", headers=h("t-anna", "a1"), json={"person": "ben"})
    assert r.status_code == 422 and store.rows == {}


def _halt(folder: Path, *, active: bool) -> None:
    doc = {"active": active, "since": NOW, "reason": "drill", "by": "host:root"}
    tmp = folder / ".halt.tmp"
    tmp.write_text(json.dumps(doc), encoding="utf-8")
    tmp.replace(folder / "halt.json")


@pytest.mark.req("FA-73", "NF-06")
def test_the_platform_halt_holds_the_window_at_once_and_lifting_frees_it(tmp_path: Path) -> None:
    c, s = stack(halt=HaltGuard(tmp_path))
    say(c, "anna")
    assert events(s) == ["anna"]
    _halt(tmp_path, active=True)
    started = time.monotonic()
    html = say(c, "anna")
    assert time.monotonic() - started < 10  # noqa: PLR2004 - OPS-20-A3
    assert events(s) == ["anna"] and STOPPED in html
    _halt(tmp_path, active=False)
    say(c, "anna")
    assert events(s) == ["anna", "anna"]


@pytest.mark.req("FA-73", "NF-06")
def test_the_platform_halt_survives_a_restart_of_assist_api(tmp_path: Path) -> None:
    _halt(tmp_path, active=True)
    c, s = stack(halt=HaltGuard(tmp_path))
    say(c, "ben")
    assert events(s) == []


@pytest.mark.req("FA-73", "NF-06")
def test_a_missing_halt_folder_counts_as_a_halt(tmp_path: Path) -> None:
    c, s = stack(halt=HaltGuard(tmp_path / "absent"))
    say(c, "ben")
    assert events(s) == []
