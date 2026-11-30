"""Knowledge questions through the knowledge map (FA-40, FA-41, FA-42).

Every company fact comes from a source the map offered for the need, and
carries that source as its reference. If the map abstains, the answer says
so; if only a reference source exists, the answer names its location. After
use, the outcome is reported per source. The bearer token is a step token of
the gate for audience `mcp-knowledge-map` (SE-02); this client never sees the
standing grant.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

OUTCOMES = ("answered", "partial", "empty", "wrong_source")


class AnswerError(ValueError):
    pass


@dataclass(frozen=True)
class Hit:
    source_id: str
    system: str
    reference_only: bool
    location: str


@dataclass(frozen=True)
class RouteResult:
    need: str
    hits: tuple[Hit, ...]
    abstention: bool
    abstention_code: str | None


@dataclass(frozen=True)
class Statement:
    text: str
    source_id: str


@dataclass(frozen=True)
class Answer:
    kind: str  # answer | not_found | location
    statements: tuple[Statement, ...] = ()
    location_hint: str = ""


class KnowledgeMap:
    def __init__(self, http: httpx.AsyncClient, *, token_for: Callable[[], str]) -> None:
        self.http = http
        self.token_for = token_for

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = await self.http.post(
            path, json=body, headers={"Authorization": f"Bearer {self.token_for()}"}
        )
        r.raise_for_status()
        return dict(r.json())

    async def route(self, need: str) -> RouteResult:
        data = await self._post("/api/v1/route", {"need": need})
        hits = tuple(
            Hit(
                source_id=str(item["source_id"]),
                system=str(item.get("system", "")),
                reference_only="instruction" in item,
                location=str(item.get("coverage") or item.get("system") or ""),
            )
            for item in data.get("results", [])
        )
        return RouteResult(need, hits, bool(data.get("abstention")), data.get("abstention_code"))

    async def report_outcome(self, need: str, source_id: str, outcome: str) -> None:
        if outcome not in OUTCOMES:
            raise ValueError(f"unknown outcome {outcome!r}")
        await self._post(
            "/api/v1/outcome", {"need": need, "source_id": source_id, "outcome": outcome}
        )


def compose_answer(route: RouteResult, statements: list[Statement]) -> Answer:
    """Assemble the answer; refuse any statement without an offered source."""
    offered = {h.source_id for h in route.hits if not h.reference_only}
    for s in statements:
        if not s.source_id:
            raise AnswerError("every statement needs a reference")
        if s.source_id not in offered:
            raise AnswerError(f"source {s.source_id} was not offered by the map")
    if statements:
        return Answer("answer", tuple(statements))
    references = [h for h in route.hits if h.reference_only]
    if references:
        return Answer("location", (), "; ".join(h.location for h in references))
    return Answer("not_found")
