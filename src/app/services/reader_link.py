"""The core's link to assist-reader (AR-04, OP-02, ASS-35).

The core never gives foreign content to a model of its own: it sends the task
and the text to `assist-reader`, which sits on a network with the model
gateway alone, and takes back only the fields the reader let through. The turn
checks them again with `reader.accept`, so a reader that answers out of
contract can hand on nothing either. A dropped answer comes back as
`ReaderRejectedError`; a model error at the reader, a reader that cannot be
reached and any answer out of contract as `ModelError`. Neither carries the
text.

With the text goes its data class: the ceiling of the reader alias's route in
the platform catalog, read before every request, which also bounded the text.
The reader names it to the model gateway (ASS-36). A closed route sends
nothing to the reader.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import httpx

from app.core.planner import READER_MAX_CHARS
from app.core.reader import ReaderRejectedError
from app.models.client import ModelError
from app.models.routes import ROUTE_CLASS_CODE, Route

_MODEL_CODE = re.compile(r"ASSIST-MODEL-[A-Z]+(?:-[A-Z]+)*")
_OK, _DROPPED, _MODEL = 200, 422, 503


def _invalid() -> ModelError:
    return ModelError("assist-reader answered out of contract", "ASSIST-MODEL-INVALID")


def _raw(value: object) -> object:
    """The reader's fields as the model gave them: `{"foreign": text}` back to text."""
    if isinstance(value, dict):
        if set(value) == {"foreign"} and isinstance(value["foreign"], str):
            return value["foreign"]
        return {k: _raw(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_raw(v) for v in value]
    return value


class ServiceReader:
    """`ReaderPort` over HTTP to assist-reader."""

    def __init__(self, http: httpx.AsyncClient, *, route: Callable[[], Route]) -> None:
        self.http = http
        self.route = route

    async def read_text(self, task: str, text: str) -> object:
        route = self.route()
        if route.closed:
            raise ModelError(
                "the platform catalog names no valid class for the reader's model route",
                ROUTE_CLASS_CODE,
                "upstream_unavailable",
            )
        body = {"task": task, "content": text[:READER_MAX_CHARS], "data_class": route.data_class}
        try:
            r = await self.http.post("/read", json=body)
        except httpx.HTTPError as exc:
            raise ModelError("assist-reader unreachable", "ASSIST-MODEL-UNREACHABLE") from exc
        try:
            answer: Any = r.json()
        except ValueError:
            raise _invalid() from None
        if not isinstance(answer, dict):
            raise _invalid()
        if r.status_code == _OK:
            fields = answer.get("fields")
            if answer.get("task") != task or not isinstance(fields, dict):
                raise _invalid()
            return _raw(fields)
        code = answer.get("code")
        if r.status_code == _DROPPED and code == "ASSIST-READER-SCHEMA":
            # The reader dropped the answer; its report never leaves the reader.
            raise ReaderRejectedError(
                {"task": task, "reason": "dropped by assist-reader", "digest": ""}
            )
        if r.status_code == _MODEL and isinstance(code, str) and _MODEL_CODE.fullmatch(code):
            raise ModelError("model error at assist-reader", code)
        raise _invalid()
