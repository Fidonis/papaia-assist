"""Model choice by data class, fitness limits and budget per assistant (AR-12, AR-14, FA-75).

The budget path is checked against a stand-in of LiteLLM's error answer, not
on a live LiteLLM with virtual keys (the development stack runs LiteLLM
without its database).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping

import httpx
import pytest
from standins.routes import Routes

from app.core.content import DataClass
from app.models.client import ModelClient, ModelError
from app.models.gateway import CHAT
from app.models.policy import ModelPolicy, ModelRoute, PolicyError

ROUTES = (
    ModelRoute("local-medium", local=True, fit=True),
    ModelRoute("local-small", local=True, fit=False),
    ModelRoute("hosted-large", local=False, fit=True, max_class=DataClass.INTERNAL),
)


@pytest.mark.req("AR-12")
@pytest.mark.parametrize(
    ("cls", "allowed"),
    [
        (DataClass.PUBLIC, {"local-medium", "local-small", "hosted-large"}),
        (DataClass.INTERNAL, {"local-medium", "local-small", "hosted-large"}),
        (DataClass.CONFIDENTIAL, {"local-medium", "local-small"}),
        (DataClass.RESTRICTED, {"local-medium", "local-small"}),
    ],
)
def test_data_class_decides_the_allowed_models(cls: DataClass, allowed: set[str]) -> None:
    assert {r.name for r in ModelPolicy(ROUTES).allowed(cls)} == allowed


@pytest.mark.req("AR-12")
@pytest.mark.sector("G-03", "N-02")
def test_choice_refuses_a_model_above_its_class() -> None:
    with pytest.raises(PolicyError) as err:
        ModelPolicy(ROUTES).choose(DataClass.CONFIDENTIAL, prefer="hosted-large")
    assert err.value.code == "ASSIST-MODEL-DATA-CLASS"


@pytest.mark.req("AR-14", "SE-25")
def test_fitness_of_the_chosen_model_limits_the_levels() -> None:
    p = ModelPolicy(ROUTES)
    assert p.choose(DataClass.INTERNAL, prefer="local-medium").fit is True
    assert p.choose(DataClass.INTERNAL, prefer="local-small").fit is False


def _litellm(status: int, body: Mapping[str, object]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer sk-assist-mira"
        return httpx.Response(status, content=json.dumps(body))

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://llm")


@pytest.mark.req("FA-75")
def test_budget_exceeded_gives_an_understandable_error() -> None:
    body = {
        "error": {
            "message": "Budget has been exceeded! Current cost: 1.2, Max budget: 1.0",
            "type": "budget_exceeded",
            "code": "400",
        }
    }
    client = ModelClient(_litellm(400, body), key="sk-assist-mira", routes=Routes().route)
    with pytest.raises(ModelError) as err:
        asyncio.run(client.chat(CHAT, [{"role": "user", "content": "Hallo"}]))
    assert err.value.code == "ASSIST-MODEL-BUDGET"


@pytest.mark.req("FA-75")
def test_rate_limit_is_its_own_code() -> None:
    client = ModelClient(
        _litellm(429, {"error": {"message": "rate limit"}}),
        key="sk-assist-mira",
        routes=Routes().route,
    )
    with pytest.raises(ModelError) as err:
        asyncio.run(client.chat(CHAT, [{"role": "user", "content": "Hallo"}]))
    assert err.value.code == "ASSIST-MODEL-RATE"


@pytest.mark.req("AR-12")
def test_successful_call_returns_the_message() -> None:
    body = {"choices": [{"message": {"role": "assistant", "content": "Guten Tag"}}]}
    client = ModelClient(_litellm(200, body), key="sk-assist-mira", routes=Routes().route)
    msg = asyncio.run(client.chat(CHAT, [{"role": "user", "content": "Hallo"}]))
    assert msg["content"] == "Guten Tag"
