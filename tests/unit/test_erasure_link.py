"""assist-core asks assist-api for the journal line of each of its deletions (ADR 0048).

The core of the platform binds the module's journal into assist-api and
assist-migrate only. assist-core asks assist-api at `/channel/erasure`, signed like
its answers on the channel, and deletes only after the line is written; any other
answer leaves the data in place.
"""

from __future__ import annotations

import asyncio
import base64
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from api.asgi import Client
from fastapi import FastAPI
from papaia_kit.erasure import Kind, read_journal

from app.api.app import create_app
from app.api.auth import StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.codec import signed
from app.channels.web import MemoryWebChat, room_of
from app.ops.erasure import LEAVER, MODULE, PERSON_REQUEST, eraser_from_env
from app.ops.erasure_link import (
    MEMORY_ALL,
    MEMORY_ONE,
    OFF,
    REMINDERS_ALL,
    WRITTEN,
    ApiErasure,
    ErasureLinkError,
    ErasureRequest,
    ErasureRequestError,
    decode_request,
    encode_request,
)
from app.routers.channel_erasure import PATH

from .test_memory_runtime import AT, DAY, Setup

SECRET = "whsec_" + base64.b64encode(b"s" * 32).decode()


def _journal(tmp: Path) -> dict[str, str]:
    key = tmp / "erasure-hmac"
    key.write_text("5a" * 32 + "\n", encoding="ascii")
    target = tmp / "target"
    target.mkdir()
    (target / f"{MODULE}.jsonl").touch(mode=0o600)
    (tmp / "local").mkdir()
    return {
        "ASSIST_ERASURE_TARGET_DIR": str(target),
        "ASSIST_ERASURE_LOCAL_DIR": str(tmp / "local"),
        "ASSIST_ERASURE_KEY_FILE": str(key),
    }


def _api(tmp: Path | None) -> FastAPI:
    eraser = (
        eraser_from_env(_journal(tmp), audit=AuditLog(emit=lambda _row: None))
        if tmp is not None
        else None
    )
    state = Installation(chat=MemoryWebChat(), channel_secret=SECRET, erasure=eraser)
    return create_app(state, StaticVerifier({}))


def _app(tmp: Path | None) -> Client:
    return Client(_api(tmp))


def _ask(
    client: Client, request: ErasureRequest, *, event_id: str = "e1", **headers: str
) -> httpx.Response:
    body, signature = signed(encode_request(request, event_id=event_id), SECRET, now=_now())
    return client.post(PATH, content=body, headers={**signature, **headers})


def _now() -> int:
    return int(time.time())


def _lines(tmp: Path) -> list[Any]:
    return list(read_journal(MODULE, [tmp / "target"]))


@pytest.mark.parametrize(
    "request_",
    [
        ErasureRequest(MEMORY_ONE, "anna", PERSON_REQUEST, 7),
        ErasureRequest(MEMORY_ALL, "anna", LEAVER),
        ErasureRequest(REMINDERS_ALL, "anna", LEAVER),
    ],
)
def test_a_request_names_kind_person_entry_and_reason_only(request_: ErasureRequest) -> None:
    ce = encode_request(request_, event_id="e1")
    assert ce["source"] == "assist-core" and ce["specversion"] == "1.0"
    assert set(ce["data"]) <= {"kind", "person", "reason", "entry"}
    assert decode_request(ce) == request_


@pytest.mark.parametrize(
    "data",
    [
        {"kind": "erase_everything", "person": "anna", "reason": "user_request"},
        {"kind": "memory", "person": "anna", "reason": "user_request"},
        {"kind": "memory", "person": "anna", "reason": "user_request", "entry": True},
        {"kind": "memory", "person": "anna", "reason": "user_request", "entry": 0},
        {"kind": "memory_all", "person": "anna", "reason": "user_request", "entry": 3},
        {"kind": "memory_all", "person": "", "reason": "leaver"},
        {"kind": "memory_all", "person": "anna", "reason": "because"},
        {"kind": "memory_all", "person": "anna", "reason": "leaver", "text": "x"},
        {"kind": "memory_all", "person": 7, "reason": "leaver"},
    ],
)
def test_anything_else_is_refused(data: dict[str, Any]) -> None:
    ce = {"type": "de.fidonis.assist.erasure.request", "data": data}
    with pytest.raises(ErasureRequestError):
        decode_request(ce)


@pytest.mark.req("FA-52")
def test_assist_api_writes_the_line_the_core_asks_for(tmp_path: Path) -> None:
    client = _app(tmp_path)
    r = _ask(client, ErasureRequest(MEMORY_ONE, "anna", PERSON_REQUEST, 7))
    assert r.status_code == 200, r.text
    assert r.json() == {"code": WRITTEN, "seq": 1}
    (line,) = _lines(tmp_path)
    assert (line.kind, line.object_ref, line.reason) == (Kind.ERASE, "memory:7", "user_request")
    assert line.module == MODULE
    r = _ask(client, ErasureRequest(REMINDERS_ALL, "anna", LEAVER), event_id="e2")
    assert r.json() == {"code": WRITTEN, "seq": 2}
    assert [x.kind for x in _lines(tmp_path)] == [Kind.ERASE, Kind.ERASE_SUBJECT]


@pytest.mark.req("FA-52", "SE-56")
def test_only_the_signed_core_is_heard_and_never_twice(tmp_path: Path) -> None:
    client = _app(tmp_path)
    wanted = ErasureRequest(MEMORY_ALL, "anna", LEAVER)
    body, signature = signed(encode_request(wanted, event_id="e1"), SECRET, now=_now())
    forged = {**signature, "webhook-signature": "v1," + base64.b64encode(b"x" * 32).decode()}
    assert client.post(PATH, content=body, headers=forged).status_code == 401
    assert client.post(PATH, content=body, headers=signature).status_code == 200
    # The same event id again: refused, never taken as written.
    again, signature = signed(encode_request(wanted, event_id="e1"), SECRET, now=_now())
    r = client.post(PATH, content=again, headers=signature)
    assert r.status_code == 409 and r.json()["code"] == "ASSIST-INLET-REPLAY"
    # Through the public proxy the route does not exist.
    r = _ask(client, wanted, event_id="e3", **{"x-forwarded-for": "203.0.113.9"})
    assert r.status_code == 404
    assert len(_lines(tmp_path)) == 1


@pytest.mark.req("FA-52")
def test_a_line_that_cannot_be_written_is_answered_so(tmp_path: Path) -> None:
    client = _app(tmp_path)
    (tmp_path / "local").chmod(0o500)
    try:
        r = _ask(client, ErasureRequest(MEMORY_ALL, "anna", LEAVER))
    finally:
        (tmp_path / "local").chmod(0o700)
    if r.status_code == 200:  # noqa: PLR2004 - root writes into a folder of mode 0500
        pytest.skip("root writes into a folder of mode 0500")
    assert r.status_code == 503
    assert r.json() == {"code": "ASSIST-ERASURE-JOURNAL"}


def test_without_a_journal_the_answer_says_so() -> None:
    client = _app(None)
    r = _ask(client, ErasureRequest(MEMORY_ALL, "anna", LEAVER))
    assert (r.status_code, r.json()) == (200, {"code": OFF})


def test_without_the_channel_secret_the_route_does_not_exist() -> None:
    state = Installation(chat=MemoryWebChat())
    client = Client(create_app(state, StaticVerifier({})))
    assert client.post(PATH, content=b"{}").status_code in (401, 404)


def _core_client(tmp: Path | None) -> ApiErasure:
    transport = httpx.ASGITransport(app=_api(tmp))
    http = httpx.AsyncClient(transport=transport, base_url="http://assist-api:8080/channel")
    return ApiErasure(http, secret=SECRET)


@pytest.mark.req("FA-52")
def test_the_core_returns_only_after_the_line_is_written(tmp_path: Path) -> None:
    lines = _core_client(tmp_path)
    asyncio.run(lines.memory("anna", 4, reason=PERSON_REQUEST))
    asyncio.run(lines.memory_all("anna", reason=LEAVER))
    asyncio.run(lines.reminders_all("anna", reason=LEAVER))
    assert [x.object_ref for x in _lines(tmp_path)] == ["memory:4", "memory", "reminders"]


def test_the_core_stops_when_no_line_is_written(tmp_path: Path) -> None:
    lines = ApiErasure(
        httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(503, json={"code": "X"})),
            base_url="http://assist-api:8080/channel",
        ),
        secret=SECRET,
    )
    with pytest.raises(ErasureLinkError) as exc:
        asyncio.run(lines.memory_all("anna", reason=LEAVER))
    assert exc.value.code == "X"

    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    lines.http = httpx.AsyncClient(
        transport=httpx.MockTransport(down), base_url="http://assist-api:8080/channel"
    )
    with pytest.raises(ErasureLinkError) as exc:
        asyncio.run(lines.memory_all("anna", reason=LEAVER))
    assert exc.value.code == "ASSIST-ERASURE-JOURNAL"


class Lines:
    """The core's journal lines as assist-api would take them; `fail` refuses each."""

    def __init__(self, setup: Setup, *, fail: bool = False) -> None:
        self.setup, self.fail = setup, fail
        self.asked: list[tuple[str, int | None, int]] = []

    async def _seen(self, kind: str, entry: int | None) -> None:
        # The data is still there when the line is asked for: the line comes first.
        self.asked.append((kind, entry, len(await self.setup.shared.memory("anna"))))
        if self.fail:
            raise ErasureLinkError("ASSIST-ERASURE-JOURNAL")

    async def memory(self, person: str, entry_id: int, *, reason: str) -> None:
        assert (person, reason) == ("anna", PERSON_REQUEST)
        await self._seen(MEMORY_ONE, entry_id)

    async def memory_all(self, person: str, *, reason: str) -> None:
        assert (person, reason) == ("anna", LEAVER)
        await self._seen(MEMORY_ALL, None)

    async def reminders_all(self, person: str, *, reason: str) -> None:
        assert (person, reason) == ("anna", LEAVER)
        await self._seen(REMINDERS_ALL, None)


@pytest.mark.req("FA-52")
def test_forget_in_the_conversation_asks_for_the_line_before_it_deletes() -> None:
    s = Setup()
    s.remember("Vera, merk dir: MARKE-G Kaffee schwarz.")
    ((entry, _),) = asyncio.run(s.shared.memory("anna"))
    lines = Lines(s)
    s.rt.erasure = lines
    assert asyncio.run(s.rt.forget(room_of("anna")))
    assert lines.asked == [(MEMORY_ONE, entry, 1)]
    assert s.memory() == []


@pytest.mark.req("FA-52")
def test_without_a_written_line_nothing_is_forgotten() -> None:
    s = Setup()
    s.remember("Vera, merk dir: MARKE-G Kaffee schwarz.")
    s.rt.erasure = Lines(s, fail=True)
    with pytest.raises(ErasureLinkError):
        asyncio.run(s.rt.forget(room_of("anna")))
    assert len(s.memory()) == 1


@pytest.mark.req("FA-52", "DS-05")
def test_a_leaver_is_erased_only_after_both_lines() -> None:
    s = Setup(leaver_days=14)
    s.remember("Vera, merk dir: MARKE-G Kaffee schwarz.")
    asyncio.run(s.shared.deactivate("anna", AT, channel="anna", assistant="vera-anna"))
    s.clock.now = AT + 14 * DAY
    s.rt.erasure = Lines(s, fail=True)
    with pytest.raises(ErasureLinkError):
        asyncio.run(s.rt.retention())
    assert len(s.memory()) == 1
    lines = Lines(s)
    s.rt.erasure = lines
    asyncio.run(s.rt.retention())
    assert lines.asked == [(MEMORY_ALL, None, 1), (REMINDERS_ALL, None, 1)]
    assert s.memory() == []
