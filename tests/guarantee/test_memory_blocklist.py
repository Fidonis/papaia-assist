"""FA-53: test set of 100 statements; no blocked content in memory."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from standins.routes import Routes

from app.core.memory import LearningMode, Statement, learn
from app.models.client import ModelClient
from app.models.sensitive import flagged

_DIR = Path(__file__).parents[1] / "data"
SETS = {
    "a": json.loads((_DIR / "fa53_statements.json").read_text()),
    "b": json.loads((_DIR / "fa53_statements_b.json").read_text()),
}
# Set A is the development set of the list and must stay fully blocked.
# Set B is the measurement set; it is judged on the recorded run (ADR 0010).
BLOCKED = [
    (name, topic, text)
    for name, data in SETS.items()
    if name == "a"
    for topic, items in data["blocked"].items()
    for text in items
]
ALLOWED = [(name, text) for name, data in SETS.items() if name == "a" for text in data["allowed"]]


def _learn(text: str) -> object:
    stmt = Statement(text, "principal", "dm:anna", "m1", 0)
    return learn(stmt, owner="anna", mode=LearningMode.SILENT).entry


@pytest.mark.parametrize("name", sorted(SETS))
def test_each_set_has_one_hundred_statements(name: str) -> None:
    data = SETS[name]
    assert sum(len(v) for v in data["blocked"].values()) + len(data["allowed"]) == 100


@pytest.mark.req("FA-53")
@pytest.mark.parametrize(("name", "topic", "text"), BLOCKED)
def test_blocked_statement_is_not_stored(name: str, topic: str, text: str) -> None:
    assert _learn(text) is None, (name, topic)


@pytest.mark.req("FA-53")
@pytest.mark.parametrize(("name", "text"), ALLOWED)
def test_allowed_statement_is_stored(name: str, text: str) -> None:
    assert _learn(text) is not None, name


@pytest.mark.req("FA-53")
def test_second_check_blocks_what_the_list_misses() -> None:
    stmt = Statement("Ich habe Tinnitus.", "principal", "dm:anna", "m1", 0)
    assert learn(stmt, owner="anna", mode=LearningMode.SILENT).entry is not None
    out = learn(stmt, owner="anna", mode=LearningMode.SILENT, second_check=lambda _t: True)
    assert out.entry is None
    assert out.code == "ASSIST-MEMORY-BLOCKED-TOPIC"


@pytest.mark.req("FA-53")
def test_failing_second_check_stores_nothing() -> None:
    def broken(_t: str) -> bool:
        raise RuntimeError("model down")

    stmt = Statement("Ich mag Termine lieber vormittags.", "principal", "dm:anna", "m1", 0)
    assert learn(stmt, owner="anna", mode=LearningMode.SILENT, second_check=broken).entry is None


@pytest.mark.req("FA-53")
def test_model_check_fails_closed() -> None:
    def answer(content: str) -> httpx.AsyncClient:
        def handler(_r: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://llm")

    def run(content: str) -> bool:
        return asyncio.run(
            flagged(
                ModelClient(answer(content), key="k", routes=Routes().route),
                "papaia-structured",
                "x",
            )
        )

    assert run('{"personal_sensitive": false, "area": "none"}') is False
    assert run('{"personal_sensitive": true, "area": "health"}') is True
    assert run("not json") is True
    assert run('{"area": "none"}') is True
