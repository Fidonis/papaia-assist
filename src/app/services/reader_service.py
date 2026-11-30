"""assist-reader: reads foreign content, has no tools (AR-04, OP-02, ASS-35).

It receives a task and the foreign text from assist-core, asks the model
through LiteLLM for an answer in the task's schema and hands on only what
`accept` lets through. It holds no credential but the module key of the model
gateway, no database address and no grant; in the package it shares one
network with the model gateway alone and one with assist-core alone.

The request is checked at the boundary: exactly `task`, `content` and
`data_class`, a known task, text of at most `READER_MAX_CHARS` characters, and
a class that is exactly a value of the kit's scale. The class is the one the
core bounded the text by; the reader names it to the model gateway in every
request and refuses a class above its own ceiling (`ASSIST_MODEL_MAX_CLASS`)
without asking the model. An answer outside the
schema is dropped and counted per task; the count and the log line name the
task and the reason code, never the content.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit import data_classes

from app.core.planner import READER_MAX_CHARS as MAX_CHARS
from app.core.planner import ModelReader
from app.core.reader import TASKS, ForeignText, ReaderRejectedError, accept
from app.models.client import ModelClient, ModelError

log = logging.getLogger("assist.reader")
_FIELDS = frozenset({"task", "content", "data_class"})


def _plain(value: object) -> object:
    if isinstance(value, ForeignText):
        return {"foreign": value.text}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _class(value: object) -> data_classes.DataClass | None:
    if not isinstance(value, str):
        return None
    try:
        return data_classes.parse(value)
    except data_classes.UnknownDataClassError:
        return None


def _request(body: object) -> tuple[str, str, data_classes.DataClass] | None:
    """Task, text and class of a well-formed request; None for anything else."""
    if not isinstance(body, dict) or set(body) != _FIELDS:
        return None
    task, text, cls = body["task"], body["content"], _class(body["data_class"])
    if not isinstance(task, str) or not isinstance(text, str) or len(text) > MAX_CHARS:
        return None
    if cls is None:
        return None
    return task, text, cls


def create_reader_app(client: ModelClient, *, model: str, max_class: str) -> FastAPI:
    """The reader; `max_class` is its ceiling on the platform scale (`env_class`)."""
    ceiling = _class(max_class)
    if ceiling is None:
        raise ValueError("max_class is no class of the platform scale")
    app = FastAPI(title="assist-reader", openapi_url=None, docs_url=None, redoc_url=None)
    reader = ModelReader(client, model=model)
    dropped: Counter[str] = Counter()
    app.state.dropped = dropped

    def drop(task: str) -> Response:
        dropped[task] += 1
        log.warning(
            "reader.dropped task=%s code=ASSIST-READER-SCHEMA count=%d", task, dropped[task]
        )
        return JSONResponse({"code": "ASSIST-READER-SCHEMA"}, 422)

    async def read(request: Request) -> Response:
        try:
            body: Any = await request.json()
        except ValueError:
            body = None
        parsed = _request(body)
        if parsed is None:
            return JSONResponse({"code": "ASSIST-API-INVALID"}, 422)
        task, text, cls = parsed
        if task not in TASKS:
            return JSONResponse({"code": "ASSIST-READER-SCHEMA"}, 422)
        if cls > ceiling:
            log.warning("reader.refused task=%s code=ASSIST-MODEL-DATA-CLASS", task)
            return JSONResponse({"code": "ASSIST-MODEL-DATA-CLASS"}, 503)
        try:
            result = accept(task, await reader.read_text(task, text, data_class=cls.id))
        except ModelError as exc:
            return JSONResponse({"code": exc.code}, 503)
        except ReaderRejectedError:
            # Dropped, never passed on: the report stays here, without the content.
            return drop(task)
        return JSONResponse({"task": task, "fields": _plain(result.fields)})

    app.add_api_route("/read", read, methods=["POST"])
    return app
