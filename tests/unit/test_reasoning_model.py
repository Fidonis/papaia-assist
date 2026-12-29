"""Models that reason before they answer (AR-04, AR-05, AR-14, FA-05).

The token limit of a request counts the reasoning and the answer. The stand-in
needs a number of tokens before its answer is out: below that the answer is
empty with `finish_reason` `length`, from there on it is whole.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from typing import Any

import httpx
import pytest
from standins.routes import Routes

from app.core.catch_up import CatchUpModel
from app.core.planner import READER_TASK_MAX_TOKENS, ModelPlanner, ModelReader
from app.core.reader import TASKS, accept
from app.models.capability import RETRY_S, CapabilityCheck, probe
from app.models.client import ModelClient
from app.models.gateway import CHAT, STRUCTURED, ModelError

# Measured with a model that reasons first: 42 tokens for the probe, up to 1000 for a
# mail and up to 2149 for the result of a tool. The planner and the summary are given
# as much and more.
PROBE_NEEDS = 42
READER_NEEDS = 1000
TOOL_RESULT_NEEDS = 2149
LONG = 2500

EXTRACT = {"gist": "Rechnung 4711 ist offen.", "asks": [], "steers_assistant": False}
SAID = {"aussagen": [{"text": "Treffen am Montag.", "belege": ["11"]}]}
USER = [{"role": "user", "content": "Was ist offen?"}]
TOOL = {"type": "function", "function": {"name": "mail_unread"}}


def _call(name: str) -> dict[str, Any]:
    fn = {"name": name, "arguments": "{}"}
    return {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": fn}]}


class Reasoning:
    """The gateway in front of a model that needs `needs` tokens up to the end of its answer."""

    def __init__(self, needs: int | Mapping[str, int], answer: dict[str, Any] | None = None):
        self.needs, self.answer = needs, answer
        self.asked = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked += 1
        body = json.loads(request.content)
        needs = self.needs if isinstance(self.needs, int) else self.needs[body["model"]]
        if body["max_tokens"] < needs:
            message, reason = {"content": "", "reasoning_content": "Hm …"}, "length"
        else:
            probed = _call("probe") if "tools" in body else {"content": '{"ok": true}'}
            message, reason = self.answer or probed, "stop"
        choice = {"message": message, "finish_reason": reason}
        return httpx.Response(200, json={"choices": [choice]})

    def client(self) -> ModelClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self), base_url="http://gateway")
        return ModelClient(http, key="k", routes=Routes().route)


@pytest.mark.req("AR-14")
@pytest.mark.parametrize("needs", [PROBE_NEEDS, 1024])
def test_a_model_that_reasons_before_the_probe_is_fit(needs: int) -> None:
    assert asyncio.run(probe(Reasoning(needs).client())).state == "fit"


@pytest.mark.req("AR-14", "NF-10")
def test_a_probe_the_limit_cut_off_leaves_the_fitness_open_and_is_asked_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = [0.0]
    model = Reasoning(1025)
    check = CapabilityCheck(model.client(), clock=lambda: now[0])
    with caplog.at_level(logging.WARNING, "assist.model"):
        assert asyncio.run(check.current()).state == "unknown"
    [line] = [r.getMessage() for r in caplog.records if r.name == "assist.model"]
    assert line == f"model capability open: {CHAT}, tools: the probe was cut off at 1024 tokens"
    model.needs, now[0] = PROBE_NEEDS, RETRY_S + 1
    assert asyncio.run(check.current()).state == "fit"


@pytest.mark.req("AR-14")
def test_the_probe_of_the_schema_is_open_too_when_it_is_cut_off() -> None:
    model = Reasoning({CHAT: PROBE_NEEDS, STRUCTURED: 1025})
    assert asyncio.run(probe(model.client())).state == "unknown"
    assert model.asked == 2  # noqa: PLR2004 - the tools were there, the schema stayed open


@pytest.mark.req("AR-14")
def test_a_feature_found_missing_stays_missing_when_the_next_probe_is_cut_off() -> None:
    model = Reasoning({CHAT: PROBE_NEEDS, STRUCTURED: 1025}, {"content": "Gern."})
    cap = asyncio.run(probe(model.client()))
    assert (cap.state, cap.missing) == ("unfit", ((CHAT, "tools"),))


@pytest.mark.req("AR-04")
@pytest.mark.parametrize("needs", [READER_NEEDS, 2000])
def test_the_reader_gets_its_extract_after_a_long_reasoning(needs: int) -> None:
    model = Reasoning(needs, {"content": json.dumps(EXTRACT)})
    reader = ModelReader(model.client(), model=STRUCTURED)
    raw = asyncio.run(reader.read_text("summarize_content", "Rechnung 4711 ist offen."))
    assert accept("summarize_content", raw).fields["asks"] == []


@pytest.mark.req("AR-04")
@pytest.mark.parametrize(
    ("task", "answer"),
    [
        ("tool_result", {"facts": ["Rechnung 4711 ist offen."], "steers_assistant": False}),
        ("fill_fields", {"values": [{"field": "nummer", "value": "4711"}]}),
    ],
)
def test_a_task_with_a_long_answer_gets_the_higher_limit(task: str, answer: dict[str, Any]) -> None:
    reader = ModelReader(
        Reasoning(TOOL_RESULT_NEEDS, {"content": json.dumps(answer)}).client(), model=STRUCTURED
    )
    raw = asyncio.run(reader.read_text(task, "Rechnung 4711 ist offen."))
    assert accept(task, raw).task == task


def _most_characters(schema: dict[str, Any]) -> int:
    """The free text an answer in `schema` can hold at most."""
    if schema.get("type") == "array":
        return int(schema["maxItems"]) * _most_characters(schema["items"])
    if schema.get("type") == "object":
        return sum(_most_characters(s) for s in schema["properties"].values())
    return int(schema.get("maxLength", 0))


@pytest.mark.req("AR-04")
def test_every_task_with_as_much_text_as_a_tool_result_has_the_higher_limit() -> None:
    size = {task: _most_characters(schema) for task, schema in TASKS.items()}
    long = {task for task, most in size.items() if most >= size["tool_result"]}
    assert long == set(READER_TASK_MAX_TOKENS)
    assert max(most for task, most in size.items() if task not in long) < size["tool_result"] / 3


@pytest.mark.req("AR-05")
@pytest.mark.parametrize("needs", [READER_NEEDS, LONG])
def test_the_planner_gets_its_calls_and_its_text_after_a_long_reasoning(needs: int) -> None:
    calls = ModelPlanner(Reasoning(needs, _call("mail_unread")).client(), model=CHAT)
    assert [c.tool for c in asyncio.run(calls.plan(USER, [TOOL])).calls] == ["mail_unread"]
    text = ModelPlanner(Reasoning(needs, {"content": "Nichts."}).client(), model=CHAT)
    assert asyncio.run(text.plan(USER, [])).text == "Nichts."


@pytest.mark.req("FA-05")
@pytest.mark.parametrize("needs", [READER_NEEDS, LONG])
def test_the_summary_of_a_room_comes_after_a_long_reasoning(needs: int) -> None:
    model = Reasoning(needs, {"content": json.dumps(SAID)})
    lines = [{"id": "11", "author": "Anna", "text": "Wir treffen uns Montag."}]
    summary = CatchUpModel(model.client(), model=STRUCTURED)
    assert asyncio.run(summary.summarize(lines, "de")) == SAID


@pytest.mark.req("AR-04", "AR-05", "FA-05")
def test_an_answer_cut_off_at_the_ceiling_is_never_taken_for_one() -> None:
    client = Reasoning(4001).client()
    step = asyncio.run(ModelPlanner(client, model=CHAT).plan(USER, []))
    # The turn says that it could not finish; the reader's answer fits no schema.
    assert step.text is None and step.calls == ()
    reader = ModelReader(client, model=STRUCTURED)
    assert asyncio.run(reader.read_text("summarize_content", "x")) == ""
    with pytest.raises(ModelError):
        asyncio.run(CatchUpModel(client, model=STRUCTURED).summarize([], "de"))
