"""Service entry points and the reader as its own service (OP-01, AR-04)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from api.asgi import Client
from standins.routes import Routes

from app.models.client import ModelClient
from app.ops.metrics import Metrics
from app.services import main as entry
from app.services.reader_service import create_reader_app


def _reader(answer: object) -> Client:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "tools" not in body  # the reader has no tools
        assert body["response_format"]["type"] == "json_schema"
        content = answer if isinstance(answer, str) else json.dumps(answer)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    http = httpx.AsyncClient(base_url="http://litellm", transport=httpx.MockTransport(handler))
    return Client(
        create_reader_app(
            ModelClient(http, key="k"), model="papaia-structured", max_class="internal"
        )
    )


GOOD: dict[str, Any] = {
    "kind": "request",
    "urgency": "high",
    "waits_on_me": True,
    "reason": "Angebot",
    "suspicious": False,
    "asks": ["Preis"],
}


@pytest.mark.req("AR-04")
def test_reader_hands_on_only_schema_checked_fields_as_foreign_text() -> None:
    r = _reader(GOOD).post(
        "/read", json={"task": "classify_mail", "content": "Hallo", "data_class": "internal"}
    )
    assert r.status_code == 200
    assert r.json()["fields"]["reason"] == {"foreign": "Angebot"}
    assert r.json()["fields"]["kind"] == "request"


@pytest.mark.req("AR-04")
@pytest.mark.parametrize("answer", [{**GOOD, "send_to": "x"}, "kein json", {"kind": "x"}])
def test_reader_drops_answers_outside_the_schema(answer: object) -> None:
    r = _reader(answer).post(
        "/read", json={"task": "classify_mail", "content": "Hallo", "data_class": "internal"}
    )
    assert r.status_code == 422 and r.json()["code"] == "ASSIST-READER-SCHEMA"


def test_unknown_task_and_unknown_service_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    r = _reader(GOOD).post(
        "/read", json={"task": "send_mail", "content": "x", "data_class": "internal"}
    )
    assert r.status_code == 422
    with pytest.raises(SystemExit):
        entry.build("assist-unknown")
    monkeypatch.delenv("ASSIST_INLET_SECRET", raising=False)
    with pytest.raises(SystemExit):
        entry.build("assist-core")


def test_every_service_builds_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in {
        "ASSIST_OIDC_ISSUER": "https://kc/realms/r",
        "ASSIST_LITELLM_URL": "http://l",
        "ASSIST_LITELLM_KEY": "k",
        "ASSIST_READER_MODEL": "papaia-structured",
        "ASSIST_MODEL_MAX_CLASS": "internal",
        "ASSIST_INLET_SOURCE": "s",
        "ASSIST_INLET_SECRET": "whsec_eA==",
        "ASSIST_DB_DSN": "postgresql://assist_core@db/assist",
    }.items():
        monkeypatch.setenv(k, v)
    for s in entry.SERVICES:
        assert entry.build(s).title == s


def _api_env(monkeypatch: pytest.MonkeyPatch, **extra: str) -> None:
    monkeypatch.setenv("ASSIST_OIDC_ISSUER", "https://kc/realms/r")
    monkeypatch.delenv("ASSIST_WEB_CLIENT_ID", raising=False)
    for k in ("ASSIST_PLANNER_MODEL", "ASSIST_FITNESS_DIR"):
        monkeypatch.delenv(k, raising=False)
    for k, v in extra.items():
        monkeypatch.setenv(k, v)


@pytest.mark.req("AR-14", "SE-25")
def test_recorded_fitness_of_the_planner_model_sets_the_levels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = str(entry.ROOT / "docs" / "m0" / "raw" / "s3")
    _api_env(monkeypatch, ASSIST_PLANNER_MODEL="local-medium", ASSIST_FITNESS_DIR=raw)
    assert entry.installation_from_env().limits.model_fit is True
    _api_env(monkeypatch, ASSIST_PLANNER_MODEL="local-small", ASSIST_FITNESS_DIR=raw)
    assert entry.installation_from_env().limits.model_fit is False
    _api_env(monkeypatch)
    assert entry.installation_from_env().limits.model_fit is False  # no run: not fit


@pytest.mark.req("OP-09", "AR-08")
def test_notifications_of_flow_are_taken_only_with_a_usable_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _api_env(monkeypatch)
    for off in ("", "CHANGE_ME"):
        monkeypatch.setenv("ASSIST_FLOW_NOTICE_SECRET", off)
        assert entry.installation_from_env().flow_notice_secret == b""
    monkeypatch.setenv("ASSIST_FLOW_NOTICE_SECRET", "whsec_" + "QkJC" * 11)
    monkeypatch.setenv("ASSIST_FLOW_CONSOLE_URL", "https://flow.example.org/")
    state = entry.installation_from_env()
    assert state.flow_notice_secret == b"BBB" * 11
    assert state.flow_console == "https://flow.example.org"
    # A secret or a console address that does not fit stops the start.
    monkeypatch.setenv("ASSIST_FLOW_CONSOLE_URL", "flow.example.org")
    with pytest.raises(SystemExit, match="ASSIST_FLOW_CONSOLE_URL"):
        entry.installation_from_env()
    monkeypatch.setenv("ASSIST_FLOW_CONSOLE_URL", "")
    monkeypatch.setenv("ASSIST_FLOW_NOTICE_SECRET", "whsec_c2hvcnQ=")
    with pytest.raises(SystemExit, match="ASSIST_FLOW_NOTICE_SECRET"):
        entry.installation_from_env()


@pytest.mark.req("OP-09", "AR-08")
def test_notices_of_studio_are_taken_only_with_an_own_usable_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _api_env(monkeypatch)
    for off in ("", "CHANGE_ME"):
        monkeypatch.setenv("ASSIST_STUDIO_NOTICE_SECRET", off)
        assert entry.installation_from_env().studio_notice_secret == b""
    monkeypatch.setenv("ASSIST_STUDIO_NOTICE_SECRET", "whsec_" + "Q0ND" * 11)
    monkeypatch.setenv("ASSIST_STUDIO_CONSOLE_URL", "https://studio.example.org/")
    state = entry.installation_from_env()
    assert state.studio_notice_secret == b"CCC" * 11
    assert state.studio_console == "https://studio.example.org"
    # Each sender has its own key: the key of Flow is never Studio's.
    monkeypatch.setenv("ASSIST_FLOW_NOTICE_SECRET", "Q0ND" * 11)
    with pytest.raises(SystemExit, match="ASSIST_STUDIO_NOTICE_SECRET"):
        entry.installation_from_env()
    monkeypatch.setenv("ASSIST_FLOW_NOTICE_SECRET", "")
    monkeypatch.setenv("ASSIST_STUDIO_CONSOLE_URL", "https://studio.example.org/apps")
    with pytest.raises(SystemExit, match="ASSIST_STUDIO_CONSOLE_URL"):
        entry.installation_from_env()
    monkeypatch.setenv("ASSIST_STUDIO_CONSOLE_URL", "")
    monkeypatch.setenv("ASSIST_STUDIO_NOTICE_SECRET", "whsec_c2hvcnQ=")
    with pytest.raises(SystemExit, match="ASSIST_STUDIO_NOTICE_SECRET"):
        entry.installation_from_env()


@pytest.mark.req("FA-77", "DS-08", "OP-09")
def test_the_area_is_linked_only_when_set_and_the_export_needs_the_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _api_env(monkeypatch)
    monkeypatch.delenv("ASSIST_ME_URL", raising=False)
    monkeypatch.delenv("ASSIST_DB_DSN", raising=False)
    state = entry.installation_from_env()
    assert state.me_url == "" and state.exporter is None
    monkeypatch.setenv("ASSIST_ME_URL", "https://me.example.org/")
    monkeypatch.setenv("ASSIST_DB_DSN", "postgresql://assist_api@db/assist")
    state = entry.installation_from_env()
    assert state.me_url == "https://me.example.org/" and state.exporter is not None
    monkeypatch.setenv("ASSIST_ME_URL", "javascript:alert(1)")
    with pytest.raises(SystemExit, match="ASSIST_ME_URL"):
        entry.installation_from_env()


@pytest.mark.req("FA-05")
def test_the_catch_up_of_rooms_goes_to_the_core(monkeypatch: pytest.MonkeyPatch) -> None:
    _api_env(monkeypatch)
    monkeypatch.delenv("ASSIST_CORE_URL", raising=False)
    assert entry.installation_from_env().catch_up is None
    _api_env(
        monkeypatch,
        ASSIST_CORE_URL="http://assist-core:8080",
        ASSIST_INLET_SECRET="whsec_eA==",
        ASSIST_DB_DSN="postgresql://assist_api@db/assist",
    )
    inst = entry.installation_from_env()
    assert inst.catch_up is not None and inst.catch_up == getattr(inst.core, "catch_up", None)


@pytest.mark.req("DS-06")
@pytest.mark.parametrize("with_core", [False, True], ids=["database", "database-and-core"])
def test_the_usage_report_reads_the_database_also_with_the_core_inlet(
    monkeypatch: pytest.MonkeyPatch, with_core: bool
) -> None:
    from app.core.usage import MemoryUsage  # noqa: PLC0415
    from app.db.usage import DbUsage  # noqa: PLC0415

    _api_env(monkeypatch)
    for k in ("ASSIST_DB_DSN", "ASSIST_CORE_URL", "ASSIST_INLET_SECRET"):
        monkeypatch.delenv(k, raising=False)
    assert isinstance(entry.installation_from_env().usage, MemoryUsage)
    dsn = "postgresql://assist_api@db/assist"
    monkeypatch.setenv("ASSIST_DB_DSN", dsn)
    if with_core:
        # The add-on always sets both, so the report must keep the database store.
        monkeypatch.setenv("ASSIST_CORE_URL", "http://assist-core:8080")
        monkeypatch.setenv("ASSIST_INLET_SECRET", "whsec_eA==")
    inst = entry.installation_from_env()
    assert isinstance(inst.usage, DbUsage) and inst.usage.dsn == dsn
    assert (inst.core is not None) is with_core


@pytest.mark.req("AR-12", "SE-14")
@pytest.mark.parametrize("service", ["assist-core", "assist-reader"])
def test_a_service_that_calls_models_does_not_start_without_the_ceiling(
    monkeypatch: pytest.MonkeyPatch, service: str
) -> None:
    from app.models.gateway import CEILING_INVALID  # noqa: PLC0415

    for k, v in {
        "ASSIST_LITELLM_URL": "http://l",
        "ASSIST_LITELLM_KEY": "k",
        "ASSIST_INLET_SOURCE": "s",
        "ASSIST_INLET_SECRET": "whsec_eA==",
        "ASSIST_DB_DSN": "postgresql://assist_core@db/assist",
    }.items():
        monkeypatch.setenv(k, v)
    for value in (None, "restricted"):
        if value is None:
            monkeypatch.delenv("ASSIST_MODEL_MAX_CLASS", raising=False)
        else:
            monkeypatch.setenv("ASSIST_MODEL_MAX_CLASS", value)
        with pytest.raises(SystemExit) as stop:
            entry.build(service)
        assert str(stop.value) == CEILING_INVALID


@pytest.mark.req("AR-14", "SE-56")
def test_the_operator_sees_an_unfit_model_with_the_metrics_token() -> None:
    import asyncio  # noqa: PLC0415

    from app.models.capability import CapabilityCheck  # noqa: PLC0415

    from .test_model_gateway import gateway  # noqa: PLC0415

    http = httpx.AsyncClient(
        transport=httpx.MockTransport(gateway("no_tools")), base_url="http://g"
    )
    capability = CapabilityCheck(ModelClient(http, key="k", routes=Routes().route))
    asyncio.run(capability.current())

    class Inbox:
        async def put(self, event: dict[str, Any]) -> bool:
            return False

        async def backlog(self) -> int:
            return 0

    token = "t" * 32
    app = entry.core_app(
        Inbox(),
        secrets={"s": "whsec_eA=="},
        metrics=Metrics(),
        metrics_token=token,
        capability=capability,
    )
    c = Client(app)
    assert c.get("/status/model").status_code == 401
    body = c.get("/status/model", headers={"Authorization": f"Bearer {token}"}).json()
    assert body["state"] == "Modell ungeeignet: tools"
    assert body["missing"] == [["papaia-chat", "tools"]]
    assert "Gespräche mit Funktionen sind gesperrt" in body["message"]
