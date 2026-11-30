"""Live delivery into the open chat window (ASS-42-A2, ASS-14-A1; F-ASS-15).

The window keeps one event stream open (`GET /chat/events`, server-sent
events on the page's own session). When a line of the person arrives, a due
reminder or an answer, the stream names its number and the window redraws
its lines at once, without a reload. The stream carries numbers only, never a
text, and only the lines of the person signed in: before each event the
server checks her sign-in again, and a stream whose sign-in ended stops.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import httpx
import pytest

from app.api.app import UNCOUNTED, create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.channels.web import MemoryWebChat
from app.routers import ui_chat

ANNA, BEN = "anna", "ben"
REMINDER = "reminder:" + "a" * 32 + ":2026-11-24T08:00:00Z:1"
SCRIPT = Path(ui_chat.__file__).resolve().parent.parent / "static" / "chat.js"


@pytest.fixture(autouse=True)
def _short(monkeypatch: pytest.MonkeyPatch) -> None:
    # One stream of a test lasts well under a second; the product's are longer.
    monkeypatch.setattr(ui_chat, "LIVE_S", 0.6)


def build() -> tuple[httpx.AsyncClient, Installation, dict[str, Caller]]:
    tokens = {
        "t-anna": Caller(ANNA, frozenset({"assist-member"})),
        "t-ben": Caller(BEN, frozenset({"assist-member"})),
    }
    state = Installation(chat=MemoryWebChat())
    verifier = StaticVerifier(tokens)
    app = create_app(state, verifier)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 123))
    # The verifier's own table: a test ends a sign-in by taking its token out.
    return httpx.AsyncClient(transport=transport, base_url="http://api"), state, verifier.tokens


def as_(who: str) -> dict[str, str]:
    return {"Authorization": f"Bearer t-{who}", "Accept-Language": "de"}


def events(body: str) -> list[tuple[str, str]]:
    """(event, data) of every event of a stream."""
    out = []
    for block in body.split("\n\n"):
        kind = re.search(r"^event: (.+)$", block, re.M)
        data = re.search(r"^data: (.*)$", block, re.M)
        if kind:
            out.append((kind.group(1), data.group(1) if data else ""))
    return out


async def _during(c: httpx.AsyncClient, url: str, who: str, *, then: object) -> httpx.Response:
    """Open the stream, run `then` while it is open, return the whole stream."""
    task = asyncio.create_task(c.get(url, headers=as_(who)))
    await asyncio.sleep(0.1)
    await then  # type: ignore[misc]
    return await task


@pytest.mark.req("FA-63", "AR-02")
def test_a_reminder_that_becomes_due_appears_in_the_open_window_without_a_reload() -> None:
    async def go() -> None:
        c, s, _ = build()
        await s.chat.add(ANNA, "person", "Hallo", "k1")
        async with c:
            r = await _during(
                c,
                "/chat/events?after=1",
                ANNA,
                then=s.chat.add(ANNA, "assistant", "Erinnerung: Angebot nachfassen", REMINDER),
            )
            # Then the window redraws its lines: the reminder is there, unread.
            lines = await c.get("/chat/lines", headers=as_(ANNA))
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-store"
        assert ("line", "2") in events(r.text)
        # Numbers only: the text of the reminder never travels on the stream.
        assert "Angebot" not in r.text
        assert "Angebot nachfassen" in lines.text and "data-as-unread" in lines.text

    asyncio.run(go())


@pytest.mark.req("FA-63", "SE-10")
def test_the_stream_carries_only_the_persons_own_lines() -> None:
    async def go() -> None:
        c, s, _ = build()
        async with c:
            r = await _during(
                c,
                "/chat/events?after=0",
                ANNA,
                then=s.chat.add(BEN, "assistant", "Erinnerung: Bens Termin", REMINDER),
            )
        assert [e for e in events(r.text) if e[0] == "line"] == []
        assert "Bens" not in r.text

    asyncio.run(go())


@pytest.mark.req("FA-63", "SE-06")
def test_each_event_checks_the_sign_in_again_and_an_ended_one_stops_the_stream() -> None:
    async def go() -> None:
        c, s, tokens = build()

        async def sign_out_then_deliver() -> None:
            tokens.pop("t-anna")  # the provider ended her session
            await s.chat.add(ANNA, "assistant", "Erinnerung: nach dem Ende", REMINDER)

        async with c:
            r = await _during(c, "/chat/events?after=0", ANNA, then=sign_out_then_deliver())
        found = events(r.text)
        assert [e for e in found if e[0] == "line"] == []
        assert found[-1] == ("end", "session")

    asyncio.run(go())


@pytest.mark.req("FA-63")
def test_lines_before_the_mark_are_not_sent_again_and_a_reconnect_resumes_after_its_id() -> None:
    async def go() -> None:
        c, s, _ = build()
        for n in range(3):
            await s.chat.add(ANNA, "assistant", f"Antwort {n}", f"k{n}")
        async with c:
            r = await c.get("/chat/events?after=2", headers=as_(ANNA))
            assert [e for e in events(r.text) if e[0] == "line"] == [("line", "3")]
            assert re.search(r"^id: 3$", r.text, re.M)
            # The browser's own reconnect names the last id it saw.
            again = await c.get("/chat/events?after=0", headers={**as_(ANNA), "Last-Event-ID": "3"})
            assert [e for e in events(again.text) if e[0] == "line"] == []
            # A stream ends by itself; the window opens the next one.
            assert events(again.text)[-1] == ("end", "renew")

    asyncio.run(go())


@pytest.mark.req("FA-63", "AR-15")
@pytest.mark.parametrize(
    ("query", "header"),
    [
        ("after=-1", ""),
        ("after=abc", ""),
        ("after=1" + "0" * 19, ""),
        ("after=1&person=ben", ""),
        ("after=0", "x1"),
    ],
)
def test_the_stream_refuses_anything_but_a_line_number(query: str, header: str) -> None:
    async def go() -> None:
        c, _, _ = build()
        headers = as_(ANNA) | ({"Last-Event-ID": header} if header else {})
        async with c:
            r = await c.get(f"/chat/events?{query}", headers=headers)
        assert r.status_code == 422
        assert r.json()["code"] == "ASSIST-API-INVALID"

    asyncio.run(go())


@pytest.mark.req("FA-63", "SE-06")
def test_without_a_sign_in_there_is_no_stream() -> None:
    async def go() -> None:
        c, _, _ = build()
        async with c:
            r = await c.get("/chat/events?after=0")
        assert r.status_code == 401

    asyncio.run(go())


@pytest.mark.req("FA-63")
def test_the_stream_is_no_page_and_counts_nothing() -> None:
    assert "/chat/events" in UNCOUNTED


@pytest.mark.req("FA-63", "AR-18")
def test_the_window_names_its_newest_line_and_listens_on_the_stream() -> None:
    async def go() -> None:
        c, s, _ = build()
        await s.chat.add(ANNA, "person", "Hallo", "k1")
        async with c:
            page = await c.get("/chat", headers=as_(ANNA))
        assert 'data-as-last="1"' in page.text
        assert 'data-as-live="/chat/events"' in page.text

    asyncio.run(go())
    script = SCRIPT.read_text(encoding="utf-8")
    assert "EventSource" in script and "data-as-live" in script and "data-as-last" in script


@pytest.mark.req("FA-63", "SE-10")
def test_a_line_wakes_only_the_windows_of_its_own_person_and_a_closed_one_is_forgotten() -> None:
    async def go() -> None:
        chat = MemoryWebChat()
        anna, ben = chat.new_lines.listen(ANNA), chat.new_lines.listen(BEN)
        await chat.add(ANNA, "assistant", "Erinnerung: x", REMINDER)
        assert anna.is_set() and not ben.is_set()
        await chat.notice(BEN, "Ablauf fertig", "", "n1", {})
        assert ben.is_set()
        chat.new_lines.unlisten(ANNA, anna)
        chat.new_lines.unlisten(BEN, ben)
        assert chat.new_lines._open == {}  # noqa: SLF001 - nothing kept of closed windows

    asyncio.run(go())
