"""Knowledge questions through the map (FA-40, FA-41, FA-42), against a stand-in.

Checked against a stand-in of the map's REST surface, not on a live map.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from standins.knowledge_map import Entry, MapState, app

from app.knowledge.client import (
    AnswerError,
    KnowledgeMap,
    Statement,
    compose_answer,
)


def kmap(state: MapState, token: str = "t-anna") -> KnowledgeMap:
    transport = httpx.ASGITransport(app=app(state))
    client = httpx.AsyncClient(transport=transport, base_url="http://km")
    return KnowledgeMap(client, token_for=lambda: token)


def state() -> MapState:
    return MapState(
        entries=[
            Entry("wiki:urlaub", "wiki", ("urlaub",), frozenset({"user"})),
            Entry("docs:kalkulation", "docs", ("kalkulation",), frozenset({"finance"})),
            Entry(
                "archiv:papier",
                "none",
                ("verträge 2019",),
                frozenset({"user"}),
                reference_only=True,
                location="Aktenschrank Raum 2.14",
            ),
        ],
        tokens={"t-anna": frozenset({"user"})},
    )


@pytest.mark.req("FA-40")
def test_no_source_gives_an_honest_not_found() -> None:
    r = asyncio.run(kmap(state()).route("Wie hoch ist die Kalkulation?"))
    assert r.abstention is True
    a = compose_answer(r, [])
    assert a.kind == "not_found"
    assert a.statements == ()


@pytest.mark.req("FA-40")
def test_reference_only_source_gives_its_location() -> None:
    r = asyncio.run(kmap(state()).route("Wo liegen die Verträge 2019?"))
    a = compose_answer(r, [])
    assert a.kind == "location"
    assert "Raum 2.14" in a.location_hint


@pytest.mark.req("FA-41")
def test_every_statement_carries_a_reference() -> None:
    r = asyncio.run(kmap(state()).route("Wie viele Urlaubstage?"))
    a = compose_answer(r, [Statement("30 Tage", source_id="wiki:urlaub")])
    assert a.kind == "answer"
    assert all(s.source_id for s in a.statements)
    with pytest.raises(AnswerError, match="reference"):
        compose_answer(r, [Statement("30 Tage", source_id="")])


@pytest.mark.req("FA-41")
def test_statement_from_a_source_the_map_did_not_offer_is_refused() -> None:
    r = asyncio.run(kmap(state()).route("Wie viele Urlaubstage?"))
    with pytest.raises(AnswerError, match="not offered"):
        compose_answer(r, [Statement("41.200 EUR", source_id="docs:kalkulation")])


@pytest.mark.req("FA-42")
def test_outcome_is_reported_per_used_source() -> None:
    s = state()
    km = kmap(s)
    asyncio.run(km.report_outcome("Wie viele Urlaubstage?", "wiki:urlaub", "answered"))
    assert s.outcomes == [
        {"need": "Wie viele Urlaubstage?", "source_id": "wiki:urlaub", "outcome": "answered"}
    ]
    with pytest.raises(ValueError, match="outcome"):
        asyncio.run(km.report_outcome("x", "wiki:urlaub", "great"))


@pytest.mark.req("FA-40", "SE-02")
def test_map_refuses_without_token() -> None:
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(kmap(state(), token="nope").route("Urlaub"))
