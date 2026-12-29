"""Models only through the gateway's aliases, with the module key (M-01, M-03, ASS-36).

The gateway is a stand-in on an `httpx.MockTransport`: it answers like the
kit test model in its modes (`normal`, `no_tools`, `no_json_schema`,
`status_429`, `budget`, `status_503`), so every error class is decided by
status and structured field, never by the wording of a text.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from standins.routes import Routes

from app.core.content import DataClass
from app.models.capability import CapabilityCheck, probe
from app.models.client import ModelClient, ModelError
from app.models.gateway import (
    CEILING_INVALID,
    CHAT,
    NEEDS,
    STRUCTURED,
    alias_from_env,
    ceiling_from_env,
    timeout_from_env,
)

Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler, *, key: str = "test-module-key") -> ModelClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://gateway")
    return ModelClient(http, key=key, routes=Routes().route)


def _answer(status: int, body: object) -> Handler:
    return lambda request: httpx.Response(status, content=json.dumps(body))


def _chat(client: ModelClient, alias: str = CHAT, **extra: Any) -> dict[str, Any]:
    return asyncio.run(client.chat(alias, [{"role": "user", "content": "Hallo"}], **extra))


def _error(handler: Handler, **extra: Any) -> ModelError:
    with pytest.raises(ModelError) as err:
        _chat(_client(handler), **extra)
    return err.value


@pytest.mark.req("FA-75")
@pytest.mark.parametrize(
    ("status", "body", "code", "error_class"),
    [
        (401, {"error": {"type": "auth_error"}}, "ASSIST-MODEL-KEY", "unauthenticated"),
        (403, {"error": {"type": "key_model_access_denied"}}, "ASSIST-MODEL-KEY",
         "unauthenticated"),
        (429, {"error": {"type": "rate_limit_error"}}, "ASSIST-MODEL-RATE", "rate_limited"),
        (429, {"error": {"type": "budget_exceeded"}}, "ASSIST-MODEL-BUDGET", "budget_exceeded"),
        # LiteLLM answers an exhausted key budget with 400 and the structured type.
        (400, {"error": {"type": "budget_exceeded", "code": "400"}}, "ASSIST-MODEL-BUDGET",
         "budget_exceeded"),
        (503, {"error": {"type": "service_unavailable"}}, "ASSIST-MODEL-UNREACHABLE",
         "upstream_unavailable"),
        (500, {"error": {"type": "server_error"}}, "ASSIST-MODEL-UNREACHABLE",
         "upstream_unavailable"),
        (400, {"error": {"type": "invalid_request_error"}}, "ASSIST-MODEL-FAILED",
         "contract_mismatch"),
    ],
)  # fmt: skip
def test_the_error_class_follows_status_and_structured_field(
    status: int, body: dict[str, Any], code: str, error_class: str
) -> None:
    err = _error(_answer(status, body))
    assert (err.code, err.error_class) == (code, error_class)


@pytest.mark.req("FA-75")
def test_the_wording_of_an_error_text_decides_nothing() -> None:
    # "budget" in the text of a server error is no budget error (ASS-36-A4).
    body = {"error": {"type": "server_error", "message": "Budget has been exceeded!"}}
    assert _error(_answer(500, body)).code == "ASSIST-MODEL-UNREACHABLE"
    body = {"error": {"type": "rate_limit_error", "message": "budget"}}
    assert _error(_answer(429, body)).code == "ASSIST-MODEL-RATE"
    assert _error(lambda r: httpx.Response(400, text="budget exceeded")).code == (
        "ASSIST-MODEL-FAILED"
    )


@pytest.mark.req("FA-75", "NF-10")
@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (httpx.ConnectError("refused"), "ASSIST-MODEL-UNREACHABLE"),
        (httpx.ConnectTimeout("away"), "ASSIST-MODEL-UNREACHABLE"),
        (httpx.PoolTimeout("full"), "ASSIST-MODEL-UNREACHABLE"),
        # Reached, and still working when the time limit ended: another cause for the operator.
        (httpx.ReadTimeout("slow"), "ASSIST-MODEL-TIMEOUT"),
    ],
)
def test_an_unreachable_or_slow_gateway_is_upstream_unavailable(exc: Exception, code: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    err = _error(handler)
    assert (err.code, err.error_class) == (code, "upstream_unavailable")


@pytest.mark.req("AR-12")
def test_the_module_key_and_only_the_alias_reach_the_gateway() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hallo"}}]})

    assert _chat(_client(handler, key="module-key-1")) == {"content": "Hallo", "tool_calls": []}
    [request] = seen
    assert request.url.path == "/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer module-key-1"
    body = json.loads(request.content)
    assert body == {"model": CHAT, "messages": [{"role": "user", "content": "Hallo"}]}


def _never(request: httpx.Request) -> httpx.Response:
    raise AssertionError("the request must not leave the module")


@pytest.mark.req("AR-12")
@pytest.mark.parametrize(
    ("alias", "extra"),
    [
        ("qwen2.5-7b-instruct", {}),
        ("papaia-embed", {}),
        (CHAT, {"user": "anna"}),
        (CHAT, {"metadata": {"person": "anna"}}),
        (CHAT, {"seed": 7}),
        (CHAT, {"parallel_tool_calls": False}),
        (CHAT, {"n": 2}),
        (CHAT, {"tool_choice": {"type": "function", "function": {"name": "x"}}}),
        (CHAT, {"response_format": {"type": "json_object"}}),
        (STRUCTURED, {"tools": [{"type": "function", "function": {"name": "x"}}]}),
        (CHAT, {"stream": True}),
    ],
)
def test_a_request_beyond_the_declared_needs_never_leaves(
    alias: str, extra: dict[str, Any]
) -> None:
    err = _error(_never, **{"alias": alias, **extra})
    assert (err.code, err.error_class) == ("ASSIST-MODEL-REQUEST", "contract_mismatch")


@pytest.mark.req("AR-12")
def test_a_message_with_content_parts_never_leaves() -> None:
    client = _client(_never)
    parts = [{"role": "user", "content": [{"type": "text", "text": "Hallo"}]}]
    with pytest.raises(ModelError) as err:
        asyncio.run(client.chat(CHAT, parts))
    assert err.value.code == "ASSIST-MODEL-REQUEST"


@pytest.mark.req("AR-12")
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"choices": []},
        {"choices": [{"message": "Hallo"}]},
        {"choices": [{"message": {"content": 7}}]},
        {"choices": [{"message": {"content": None, "tool_calls": [{"id": "1"}]}}]},
        {"choices": [{"message": {"tool_calls": [{"id": "1", "type": "function",
                                                   "function": {"name": "x", "arguments": {}}}]}}]},
    ],
)  # fmt: skip
def test_an_answer_outside_the_unified_shape_is_refused(body: dict[str, Any]) -> None:
    err = _error(_answer(200, body))
    assert (err.code, err.error_class) == ("ASSIST-MODEL-INVALID", "contract_mismatch")


@pytest.mark.req("AR-12")
def test_only_content_and_tool_calls_are_taken_from_an_answer() -> None:
    call = {"id": "c1", "type": "function", "function": {"name": "probe", "arguments": "{}"}}
    body = {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [call],
                    "reasoning_content": "hidden",
                    "provider_specific_fields": {"x": 1},
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    assert _chat(_client(_answer(200, body))) == {"content": None, "tool_calls": [call]}


# --- configuration -------------------------------------------------------------


@pytest.mark.req("AR-12", "SE-14")
@pytest.mark.parametrize(
    ("value", "on_assist"),
    [
        ("public", DataClass.PUBLIC),
        ("internal", DataClass.INTERNAL),
        # The scale of Assist has fewer steps: a ceiling never lets a higher class pass.
        ("partner_contact", DataClass.INTERNAL),
        ("personal", DataClass.INTERNAL),
        ("employee", DataClass.INTERNAL),
        ("confidential", DataClass.CONFIDENTIAL),
        ("special", DataClass.CONFIDENTIAL),
        ("professional_secret", DataClass.RESTRICTED),
    ],
)
def test_the_ceiling_is_read_on_the_platform_scale(value: str, on_assist: DataClass) -> None:
    assert ceiling_from_env({"ASSIST_MODEL_MAX_CLASS": value}) is on_assist


@pytest.mark.req("AR-12", "SE-14")
@pytest.mark.parametrize("value", [None, "", "restricted", "Internal", " internal", "geheim"])
def test_a_missing_or_invalid_ceiling_stops_the_start(value: str | None) -> None:
    env = {} if value is None else {"ASSIST_MODEL_MAX_CLASS": value}
    with pytest.raises(SystemExit) as stop:
        ceiling_from_env(env)
    assert str(stop.value) == CEILING_INVALID
    assert CEILING_INVALID.startswith("Modellklassen-Obergrenze fehlt oder ist ungültig.")


@pytest.mark.req("AR-12")
def test_the_aliases_are_the_declared_ones() -> None:
    assert alias_from_env(None, "ASSIST_PLANNER_MODEL", CHAT, "tools") == CHAT
    assert alias_from_env(STRUCTURED, "ASSIST_READER_MODEL",
                          STRUCTURED, "json_schema") == STRUCTURED  # fmt: skip
    for value in ("local-medium", "papaia-structured", "qwen2.5-7b"):
        with pytest.raises(SystemExit):
            alias_from_env(value, "ASSIST_PLANNER_MODEL", CHAT, "tools")
    assert dict(NEEDS) == {
        CHAT: frozenset({"chat", "tools"}),
        STRUCTURED: frozenset({"chat", "json_schema"}),
    }


@pytest.mark.req("NF-10")
def test_the_model_time_limit_is_bounded() -> None:
    assert timeout_from_env({}) == 30.0
    assert timeout_from_env({"ASSIST_MODEL_TIMEOUT_S": "120"}) == 120.0
    for value in ("0", "4", "601", "x"):
        with pytest.raises(SystemExit):
            timeout_from_env({"ASSIST_MODEL_TIMEOUT_S": value})


# --- capability check ------------------------------------------------------------


def gateway(mode: str = "normal", seen: list[dict[str, Any]] | None = None) -> Handler:
    """Answers like the kit test model in `mode`."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if seen is not None:
            seen.append(body)
        if mode == "status_503":
            return httpx.Response(503, json={"error": {"type": "service_unavailable"}})
        if "tools" in body:
            if mode == "no_tools":
                return httpx.Response(200, json={"choices": [{"message": {"content": "Gern."}}]})
            call = {
                "id": "c1",
                "type": "function",
                "function": {"name": "probe", "arguments": "{}"},
            }
            message = {"content": None, "tool_calls": [call]}
            return httpx.Response(200, json={"choices": [{"message": message}]})
        if "response_format" in body:
            text = "Gern." if mode == "no_json_schema" else '{"ok": true}'
            return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hallo"}}]})

    return handler


@pytest.mark.req("AR-14")
def test_a_model_with_every_declared_feature_is_fit() -> None:
    seen: list[dict[str, Any]] = []
    cap = asyncio.run(probe(_client(gateway(seen=seen))))
    assert cap.state == "fit" and cap.missing == ()
    assert {b["model"] for b in seen} == {CHAT, STRUCTURED}
    assert any("tools" in b for b in seen if b["model"] == CHAT)
    assert any("response_format" in b for b in seen if b["model"] == STRUCTURED)


@pytest.mark.req("AR-14")
@pytest.mark.parametrize(
    ("mode", "missing", "notice"),
    [
        ("no_tools", ((CHAT, "tools"),), "Modell ungeeignet: tools"),
        ("no_json_schema", ((STRUCTURED, "json_schema"),), "Modell ungeeignet: json_schema"),
    ],
)
def test_a_missing_feature_makes_the_model_unfit(
    mode: str, missing: tuple[tuple[str, str], ...], notice: str
) -> None:
    cap = asyncio.run(probe(_client(gateway(mode))))
    assert (cap.state, cap.missing) == ("unfit", missing)
    assert cap.status()["state"] == notice
    assert cap.status()["code"] == "ASSIST-MODEL-UNFIT"
    assert "Gespräche mit Funktionen sind gesperrt" in cap.status()["message"]


@pytest.mark.req("AR-14", "NF-10")
def test_an_unreachable_gateway_leaves_the_fitness_open_and_is_asked_again() -> None:
    now = [0.0]
    mode = ["status_503"]
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return gateway(mode[0], calls)(request)

    check = CapabilityCheck(_client(handler), clock=lambda: now[0])
    assert asyncio.run(check.current()).state == "unknown"
    asked = len(calls)
    assert asyncio.run(check.current()).state == "unknown" and len(calls) == asked
    mode[0], now[0] = "no_tools", 61.0
    assert asyncio.run(check.current()).state == "unfit"
    # A known state holds until the next check, then the alias is asked again.
    mode[0], now[0] = "normal", 120.0
    assert asyncio.run(check.current()).state == "unfit"
    now[0] = 61.0 + 601.0
    assert asyncio.run(check.current()).state == "fit"
