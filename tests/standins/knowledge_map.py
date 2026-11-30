"""Stand-in of the knowledge map REST surface (papaia-knowledge-map f62ec8c).

Only the shape the assistant uses: POST /api/v1/route and POST /api/v1/outcome
with a bearer token for audience `mcp-knowledge-map`. Field names follow the
map's `service.route` and `record_outcome`; the ranking is a keyword match.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import FastAPI, Header, HTTPException, Request

Json = dict[str, object]

OUTCOMES = ("answered", "partial", "empty", "wrong_source")


@dataclass
class Entry:
    source_id: str
    system: str
    words: tuple[str, ...]
    roles: frozenset[str]
    reference_only: bool = False
    location: str = ""


@dataclass
class MapState:
    entries: list[Entry] = field(default_factory=list)
    outcomes: list[dict[str, str]] = field(default_factory=list)
    tokens: dict[str, frozenset[str]] = field(default_factory=dict)  # token -> roles


def app(state: MapState) -> FastAPI:
    api = FastAPI()

    def roles(authorization: str | None) -> frozenset[str]:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "bearer token required")
        token = authorization.removeprefix("Bearer ")
        if token not in state.tokens:
            raise HTTPException(401, "invalid token")
        return state.tokens[token]

    @api.post("/api/v1/route")
    async def route(request: Request, authorization: str | None = Header(None)) -> Json:
        who = roles(authorization)
        need = str((await request.json()).get("need", "")).lower()
        visible = [e for e in state.entries if e.roles <= who]
        hits = [e for e in visible if any(w in need for w in e.words)]
        if not hits:
            return {
                "results": [],
                "abstention": True,
                "abstention_code": "no_match",
                "abstention_reason": "no mapped source covers this need",
            }
        out = []
        for e in hits:
            item: dict[str, object] = {
                "source_id": e.source_id,
                "system": e.system,
                "kind": "reference" if e.reference_only else "data",
                "confidence": 0.9,
                "access": [],
            }
            if e.reference_only:
                item["instruction"] = "no tool reaches this source: name its location"
                item["coverage"] = e.location
            out.append(item)
        return {"results": out, "abstention": False}

    @api.post("/api/v1/outcome")
    async def outcome(request: Request, authorization: str | None = Header(None)) -> Json:
        roles(authorization)
        body = await request.json()
        if body.get("outcome") not in OUTCOMES:
            return {"error": "unknown_outcome", "allowed": list(OUTCOMES)}
        state.outcomes.append({k: str(body[k]) for k in ("need", "source_id", "outcome")})
        return {"recorded": True}

    return api
