"""REST surface of assist-api (SE-53, SE-56, AR-15, AR-16, FA-73, FA-74, FA-77, NF-06).

Checked with a stand-in token verifier; the OIDC verifier against Keycloak is
covered by the live test in tests/guarantee/test_api_live.py.
"""

from __future__ import annotations

import time

import pytest

from app.api.app import create_app
from app.api.auth import Caller
from app.api.operations import OPERATIONS
from app.api.state import Installation
from app.core.stops import StopTarget
from app.routers.ui_chat import CHANNEL_PATHS

from .asgi import Client
from .signed_in import Aged, AgedVerifier

TOKENS: dict[str, Caller | Aged] = {
    "t-admin": Caller("erik", frozenset({"assist-admin"})),
    "t-admin-fresh": Aged(Caller("erik", frozenset({"assist-admin"}))),
    "t-anna": Caller("anna", frozenset({"assist-member"})),
    "t-anna-fresh": Aged(Caller("anna", frozenset({"assist-member"}))),
    "t-ben": Caller("ben", frozenset({"assist-member"})),
}


def client(state: Installation | None = None) -> tuple[Client, Installation]:
    s = state or Installation()
    return Client(create_app(s, AgedVerifier(TOKENS))), s


def h(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


@pytest.mark.req("SE-56")
def test_no_route_answers_without_sign_in() -> None:
    c, _ = client()
    app = c.app
    paths = {(r.path, m) for r in app.routes for m in getattr(r, "methods", set())}  # type: ignore[attr-defined]
    assert paths, "no routes"
    for path, method in paths:
        concrete = path.replace("{assistant_id}", "x").replace("{scope}", "assistant")
        concrete = concrete.replace("{value}", "x")
        r = c.request(method, concrete)
        assert r.status_code == 401, (method, path, r.status_code)
        # The chat window's channel endpoints take only answers signed by
        # assist-core; they have no sign-in and refuse everything else (ADR 0020).
        expected = "ASSIST-CHANNEL-OFF" if path in CHANNEL_PATHS else "ASSIST-API-UNAUTHENTICATED"
        if path.startswith("/api/v2/me"):
            # The personal area's module API answers in its contract's error format.
            assert r.json()["code"] == "unauthorized"
            assert r.json()["module_code"] == expected
            continue
        assert r.json()["code"] == expected


@pytest.mark.req("SE-56")
def test_invalid_token_is_refused() -> None:
    c, _ = client()
    assert c.get("/api/v1/assistants", headers=h("forged")).status_code == 401


@pytest.mark.req("SE-53")
def test_fresh_installation_is_safe() -> None:
    c, s = client()
    body = c.get("/api/v1/installation", headers=h("t-admin")).json()
    assert body["assistants"] == 0
    assert body["channels"] == []
    assert body["mail_access"] is False
    assert body["group_mode"] == "addressed_only"
    assert body["ceilings"] == {
        "read": 5,
        "private_scope": 2,
        "own_room_reply": 1,
        "shared_content": 1,
        "third_party": 1,
        "forbidden": 0,
    }
    assert s.chain.entries == []


@pytest.mark.req("FA-74", "SE-01")
def test_register_lists_assistants_with_responsible_and_changes() -> None:
    c, s = client()
    r = c.post(
        "/api/v1/assistants",
        headers=h("t-admin", **{"Idempotency-Key": "k1"}),
        json={"name": "Empfang", "principal": "function:empfang", "responsible": "dora"},
    )
    assert r.status_code == 201
    aid = r.json()["id"]
    reg = c.get("/api/v1/assistants", headers=h("t-admin")).json()
    assert reg[0]["responsible"] == "dora"
    assert reg[0]["changes"] == 1
    assert reg[0]["incidents"] == 0
    assert s.chain.entries[-1].kind == "assistant.created"
    assert c.get(f"/api/v1/assistants/{aid}", headers=h("t-admin")).json()["name"] == "Empfang"


@pytest.mark.req("SE-01")
def test_assistant_without_principal_is_refused_with_catalogue_text() -> None:
    c, _ = client()
    r = c.post(
        "/api/v1/assistants",
        headers=h("t-admin", **{"Idempotency-Key": "k1", "Accept-Language": "de"}),
        json={"name": "X", "principal": "anna", "responsible": "dora"},
    )
    assert r.status_code == 422
    assert r.json()["code"] == "ASSIST-ASSISTANT-PRINCIPAL"
    assert r.json()["message"].startswith("Ein Assistant hat genau einen Auftraggeber")


@pytest.mark.req("AR-15")
def test_writes_need_an_idempotency_key_and_replay_it() -> None:
    c, s = client()
    body = {"name": "Empfang", "principal": "function:empfang", "responsible": "dora"}
    assert c.post("/api/v1/assistants", headers=h("t-admin"), json=body).status_code == 428
    a = c.post("/api/v1/assistants", headers=h("t-admin", **{"Idempotency-Key": "k"}), json=body)
    b = c.post("/api/v1/assistants", headers=h("t-admin", **{"Idempotency-Key": "k"}), json=body)
    assert a.json() == b.json()
    assert len(s.assistants) == 1
    other = dict(body, name="Anders")
    r = c.post("/api/v1/assistants", headers=h("t-admin", **{"Idempotency-Key": "k"}), json=other)
    assert r.status_code == 409
    assert r.json()["code"] == "ASSIST-API-IDEMPOTENCY"


@pytest.mark.req("SE-56")
def test_users_cannot_administer() -> None:
    c, _ = client()
    r = c.post(
        "/api/v1/stops",
        headers=h("t-anna", **{"Idempotency-Key": "k"}),
        json={"scope": "installation", "value": "*"},
    )
    assert r.status_code == 403
    assert r.json()["code"] == "ASSIST-API-FORBIDDEN"


@pytest.mark.req("FA-73", "NF-06")
def test_stop_is_effective_for_the_next_decision() -> None:
    c, s = client()
    t0 = time.perf_counter()
    r = c.post(
        "/api/v1/stops",
        headers=h("t-admin", **{"Idempotency-Key": "s1"}),
        json={"scope": "assistant", "value": "mira"},
    )
    assert r.status_code == 201
    assert s.stops.active_for(StopTarget("zulip", "mira", "mail.draft")) == {"assistant"}
    assert time.perf_counter() - t0 < 10
    assert c.get("/api/v1/stops", headers=h("t-admin")).json() == [
        {"scope": "assistant", "value": "mira"}
    ]
    # Lifting needs a fresh sign-in (F-ASS-29).
    r = c.delete(
        "/api/v1/stops/assistant/mira", headers=h("t-admin-fresh", **{"Idempotency-Key": "s2"})
    )
    assert r.status_code == 204
    assert not s.stops.active_for(StopTarget("zulip", "mira", "mail.draft"))


@pytest.mark.req("FA-77", "FA-78")
def test_person_changes_own_settings_within_ceilings() -> None:
    c, s = client()
    r = c.get("/api/v1/me/settings", headers=h("t-anna"))
    assert r.json()["group_mode"] == "addressed_only"
    r = c.patch(
        "/api/v1/me/settings",
        headers=h("t-anna", **{"Idempotency-Key": "p1"}),
        json={"levels": {"mail.draft": 2}, "learning_mode": "off"},
    )
    assert r.status_code == 200
    assert r.json()["levels"]["mail.draft"] == 2
    assert s.chain.entries[-1].kind == "settings.changed"
    r = c.patch(
        "/api/v1/me/settings",
        headers=h("t-anna", **{"Idempotency-Key": "p2"}),
        json={"levels": {"mail.send_external": 3}},
    )
    assert r.status_code == 422
    assert r.json()["code"] == "ASSIST-LEVEL-ABOVE-CEILING"
    r = c.patch(
        "/api/v1/me/settings",
        headers=h("t-anna", **{"Idempotency-Key": "p3"}),
        json={"levels": {"payment.execute": 1}},
    )
    assert r.json()["code"] == "ASSIST-LEVEL-FORBIDDEN"
    assert c.get("/api/v1/me/settings", headers=h("t-ben")).json()["learning_mode"] == "ask"


@pytest.mark.req("FA-78")
def test_start_profile_sets_everything_at_once() -> None:
    # The profile allows more than the defaults: a recent sign-in, and the
    # organisation's release for the attentive mode (ADR 0035).
    c, _ = client(Installation(group_mode="attentive"))
    r = c.post(
        "/api/v1/me/settings/profile",
        headers=h("t-anna-fresh", **{"Idempotency-Key": "p"}),
        json={"profile": "proactive"},
    )
    assert r.json()["attentive_mode"] is True


@pytest.mark.req("AR-16")
def test_correlation_id_is_echoed_or_created() -> None:
    c, s = client()
    r = c.get("/api/v1/assistants", headers=h("t-admin", **{"X-Correlation-Id": "c-123"}))
    assert r.headers["X-Correlation-Id"] == "c-123"
    r = c.get("/api/v1/assistants", headers=h("t-admin"))
    assert len(r.headers["X-Correlation-Id"]) == 32
    span = s.spans[-1]
    assert span["correlation_id"] == r.headers["X-Correlation-Id"]
    assert set(span) == {"correlation_id", "name", "status", "duration_ms"}


@pytest.mark.req("AR-16")
def test_spans_hold_no_payload() -> None:
    c, s = client()
    c.post(
        "/api/v1/assistants",
        headers=h("t-admin", **{"Idempotency-Key": "k"}),
        json={"name": "Geheimprojekt", "principal": "function:x", "responsible": "dora"},
    )
    assert "Geheimprojekt" not in repr(s.spans)


@pytest.mark.req("AR-15")
def test_openapi_lists_every_operation_of_the_table() -> None:
    c, _ = client()
    spec = c.get("/api/v1/openapi.json", headers=h("t-admin")).json()
    ops = {spec["paths"][p][m]["operationId"] for p in spec["paths"] for m in spec["paths"][p]}
    assert ops == {o.name for o in OPERATIONS}
