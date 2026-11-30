"""The kit's model suite over every kind of model request Assist sends (M-03, PLT-41).

Each request goes through a stand-in gateway that records it in the format of
the kit test model's recording; the suite then checks every recorded request
against the model needs the manifest declares. The same suite runs in the
test stack against the recording of the real test model.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from papaia_kit.conformance import load_model_needs, run_model_suite
from standins.routes import Routes

from app.core.planner import ModelPlanner, ModelReader
from app.models.capability import probe
from app.models.client import ModelClient
from app.models.gateway import CHAT, NEEDS, STRUCTURED
from app.models.sensitive import flagged

from .test_model_gateway import gateway

MANIFEST = Path(__file__).resolve().parents[2] / "deploy" / "papaia-addon" / "papaia-app.yaml"
TOOL = {
    "type": "function",
    "function": {
        "name": "mail_unread",
        "description": "Unread mail of the person.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}


def _recorded() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    answer = gateway()

    def handler(request: httpx.Request) -> httpx.Response:
        rows.append(
            {
                "seq": len(rows) + 1,
                "at": "2026-11-22T09:00:00.000Z",
                "method": request.method,
                "path": request.url.path,
                "key_id": "test",
                "headers": {"content-type": request.headers.get("content-type", "")},
                "body": json.loads(request.content) if request.content else None,
                "mode": "normal",
                "status": 200,
            }
        )
        return answer(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://gateway")
    client = ModelClient(http, key="test-module-key", routes=Routes().route)
    planner, reader = ModelPlanner(client, model=CHAT), ModelReader(client, model=STRUCTURED)
    first = [{"role": "user", "content": "Was ist neu?"}]

    async def every_kind() -> None:
        step = await planner.plan(first, [TOOL])
        calls = [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "mail_unread", "arguments": "{}"},
            }
        ]
        assert step.calls
        await planner.plan(
            [
                *first,
                {"role": "assistant", "content": "", "tool_calls": calls},
                {"role": "tool", "tool_call_id": "c1", "content": '{"items": []}'},
            ],
            [],
        )
        await reader.read_text("summarize_content", "Bitte Angebot bis Freitag.")
        await flagged(client, STRUCTURED, "Ich mag Kaffee.")
        await probe(client)

    asyncio.run(every_kind())
    return rows


@pytest.mark.req("AR-12")
def test_every_model_request_passes_the_kits_model_suite() -> None:
    rows = _recorded()
    needs = load_model_needs(yaml.safe_load(MANIFEST.read_text(encoding="utf-8")))
    assert needs == dict(NEEDS)
    result = run_model_suite(rows, needs, source="assist")
    assert result.ok, [(c.group, c.name, c.failures) for c in result.failed]
    assert {r["body"]["model"] for r in rows} == {CHAT, STRUCTURED}
    assert len(rows) >= 6  # noqa: PLR2004 - planner twice, reader, block list, two probes
