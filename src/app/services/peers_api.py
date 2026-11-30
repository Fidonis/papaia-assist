"""The assistants' own endpoint for the exchange between them (AR-11, SE-30).

Each assistant serves its signed card at the well-known path of the
Agent2Agent protocol and receives typed intents at its own path. Every call
carries the bearer token of the calling assistant; the receiving endpoint
checks it against the identity service. The service is reachable only on
the internal network of the installation.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.errors import message
from app.peers.card import WELL_KNOWN, PeerError, SignedCard
from app.peers.exchange import PeerEndpoint, PeerRequest

STATUS = {
    "ASSIST-PEER-AUTH": 401,
    "ASSIST-PEER-OUTSIDE": 403,
    "ASSIST-PEER-RATE": 429,
    "ASSIST-PEER-LOOP": 429,
}


def create_peer_app(
    endpoints: Mapping[str, PeerEndpoint], cards: Mapping[str, SignedCard]
) -> FastAPI:
    app = FastAPI(title="assist-peers", openapi_url=None, docs_url=None, redoc_url=None)

    async def card(request: Request) -> Response:
        signed = cards.get(request.path_params["assistant"])
        if signed is None:
            return JSONResponse({"code": "ASSIST-API-NOT-FOUND"}, 404)
        return JSONResponse(
            {**signed.body, "signature": base64.b64encode(signed.signature).decode()}
        )

    async def receive(request: Request) -> Response:
        ep = endpoints.get(request.path_params["assistant"])
        if ep is None:
            return JSONResponse({"code": "ASSIST-API-NOT-FOUND"}, 404)
        auth = request.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ") if auth.startswith("Bearer ") else ""
        try:
            body = await request.json()
            req = PeerRequest(
                str(body["intent"]),
                str(body["sender"]),
                ep.card.assistant,
                str(body["correlation"]),
                int(body["depth"]),
                dict(body["body"]),
            )
        except (ValueError, KeyError, TypeError):
            code = "ASSIST-PEER-SCHEMA"
            return JSONResponse({"code": code, "message": message(code, "en")}, 422)
        try:
            return JSONResponse({"result": ep.receive(req, token=token)})
        except PeerError as exc:
            return JSONResponse(
                {"code": exc.code, "message": message(exc.code, "en")}, STATUS.get(exc.code, 422)
            )

    app.add_api_route("/peers/{assistant}" + WELL_KNOWN, card, methods=["GET"])
    app.add_api_route("/peers/{assistant}", receive, methods=["POST"])
    return app
