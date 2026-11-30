"""Journal lines assist-core asks for and assist-api writes (ADR 0048, addendum 2026-11-30).

The core of the platform binds the module's erasure journal into its writer
services only: assist-api (the service behind the personal-area entry) and
assist-migrate (the service of the action `erasure-replay`). assist-core deletes
as well, when the person says "vergiss das" in the conversation and when a leaver's
data is due after the retention period. It writes no line itself: it asks
assist-api for the line at `<ASSIST_ERASURE_WRITER_URL>/erasure` and deletes only
after assist-api answers that the line is written (or that the installation keeps
no journal). Any other answer, and no answer, leaves the data in place: the
turn ends without an answer and the person can ask again, and the retention run
tries again at its next round.

The request is a CloudEvents 1.0 envelope signed like the core's answers on the
channel (Standard Webhooks with `ASSIST_INLET_SECRET`, source `assist-core`). It
names the kind of line, the person, the entry and the reason, never content.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from app.channels.codec import signed
from app.ops.erasure import LEAVER, PERSON_REQUEST, Eraser

TYPE = "de.fidonis.assist.erasure.request"
SOURCE = "assist-core"
PATH = "/erasure"
MEMORY_ONE, MEMORY_ALL, REMINDERS_ALL = "memory", "memory_all", "reminders_all"
KINDS = frozenset({MEMORY_ONE, MEMORY_ALL, REMINDERS_ALL})
REASONS = frozenset({PERSON_REQUEST, LEAVER})
# Answers of assist-api: the line is written, or the installation keeps no journal.
WRITTEN = "ASSIST-ERASURE-WRITTEN"
OFF = "ASSIST-ERASURE-OFF"
MAX_PERSON = 255
MAX_ENTRY = 10**18


class ErasureRequestError(ValueError):
    """A request that is not one of the lines assist-core may ask for."""


class ErasureLinkError(RuntimeError):
    """No written line: the caller does not delete. `code` is assist-api's or the transport's."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ErasureRequest:
    kind: str
    person: str
    reason: str
    entry: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ErasureRequestError("unknown kind of line")
        if self.reason not in REASONS:
            raise ErasureRequestError("unknown reason")
        if not self.person or len(self.person) > MAX_PERSON:
            raise ErasureRequestError("no person")
        one = self.kind == MEMORY_ONE
        if one != (self.entry is not None):
            raise ErasureRequestError("an entry belongs to the line of one memory entry only")
        if one and (
            isinstance(self.entry, bool)
            or not isinstance(self.entry, int)
            or not 0 < self.entry < MAX_ENTRY
        ):
            raise ErasureRequestError("not an entry id")


def encode_request(
    request: ErasureRequest, *, event_id: str, source: str = SOURCE
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "kind": request.kind,
        "person": request.person,
        "reason": request.reason,
    }
    if request.entry is not None:
        data["entry"] = request.entry
    return {"specversion": "1.0", "id": event_id, "source": source, "type": TYPE, "data": data}


def decode_request(ce: Mapping[str, Any]) -> ErasureRequest:
    """The request of an envelope the inlet accepted; ErasureRequestError otherwise."""
    data = ce.get("data")
    if ce.get("type") != TYPE or not isinstance(data, dict):
        raise ErasureRequestError("not an erasure request")
    if not set(data) <= {"kind", "person", "reason", "entry"}:
        raise ErasureRequestError("unknown fields")
    kind, person, reason = data.get("kind"), data.get("person"), data.get("reason")
    if not all(isinstance(v, str) for v in (kind, person, reason)):
        raise ErasureRequestError("kind, person and reason are texts")
    return ErasureRequest(str(kind), str(person), str(reason), data.get("entry"))


def write_line(eraser: Eraser, request: ErasureRequest, *, correlation_id: object = None) -> int:
    """assist-api's side: the line the request names; returns its seq."""
    if request.kind == MEMORY_ONE:
        assert request.entry is not None  # noqa: S101 - checked by ErasureRequest
        entry = eraser.memory(
            request.person, request.entry, reason=request.reason, correlation_id=correlation_id
        )
    elif request.kind == MEMORY_ALL:
        entry = eraser.memory_all(
            request.person, reason=request.reason, correlation_id=correlation_id
        )
    else:
        entry = eraser.reminders_all(
            request.person, reason=request.reason, correlation_id=correlation_id
        )
    return entry.seq


class ApiErasure:
    """assist-core's side: asks assist-api for each line and returns once it is written."""

    def __init__(self, http: httpx.AsyncClient, *, secret: str, source: str = SOURCE) -> None:
        self.http, self.secret, self.source = http, secret, source

    async def _ask(self, request: ErasureRequest) -> None:
        # A new id for every call: a repeat of an id is refused, never taken as written.
        ce = encode_request(request, event_id=str(uuid.uuid4()), source=self.source)
        body, headers = signed(ce, self.secret, now=int(time.time()))
        try:
            r = await self.http.post(PATH, content=body, headers=headers)
        except httpx.HTTPError:
            raise ErasureLinkError("ASSIST-ERASURE-JOURNAL") from None
        try:
            answer = r.json()
        except ValueError:
            answer = None
        code = answer.get("code") if isinstance(answer, dict) else None
        if r.status_code != httpx.codes.OK or code not in (WRITTEN, OFF):
            raise ErasureLinkError(str(code or "ASSIST-ERASURE-JOURNAL"))

    async def memory(self, person: str, entry_id: int, *, reason: str) -> None:
        await self._ask(ErasureRequest(MEMORY_ONE, person, reason, entry_id))

    async def memory_all(self, person: str, *, reason: str) -> None:
        await self._ask(ErasureRequest(MEMORY_ALL, person, reason))

    async def reminders_all(self, person: str, *, reason: str) -> None:
        await self._ask(ErasureRequest(REMINDERS_ALL, person, reason))
