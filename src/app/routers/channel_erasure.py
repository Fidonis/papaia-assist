"""`POST /channel/erasure`: the lines of the erasure journal that assist-core asks for.

The core of the platform binds the module's journal into assist-api and
assist-migrate only (ADR 0048, addendum 2026-11-30); assist-core asks here for
the line of each deletion it makes and deletes only after the answer
`ASSIST-ERASURE-WRITTEN` (or `ASSIST-ERASURE-OFF` when the installation keeps no
journal). The call carries no sign-in of a person: the signature of assist-core
with the channel's secret authenticates it (`app.services.inlet`), as on
`/channel/send`. Without that secret the route does not exist.

- A call the proxy of the public host passed on (forwarding headers) finds no
  route; assist-core reaches assist-api directly.
- A repeated event id is refused (409): assist-core makes a new id for each
  call, so a repeat never stands for a written line.
- A line that cannot be written answers 503 `ASSIST-ERASURE-JOURNAL`; assist-core
  then keeps the data.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit.erasure import JournalError

from app.api.state import Installation
from app.ops.erasure_link import OFF, WRITTEN, ErasureRequestError, decode_request, write_line
from app.routers.api_due import PROXIED
from app.services.inlet import Inlet, InletError
from app.tracing import HEADER, correlation_id

PATH = "/channel/erasure"
CORE_SOURCE = "assist-core"
BODY_MAX = 4096


def register(app: FastAPI, state: Installation) -> None:
    if not state.channel_secret:
        return
    inlet = Inlet({CORE_SOURCE: state.channel_secret})

    def answer(code: str, status: int, **extra: int) -> Response:
        return JSONResponse({"code": code, **extra}, status)

    async def take(request: Request) -> Response:
        request.scope["route_name"] = "channel_erasure"
        if any(h in request.headers for h in PROXIED):
            # As if the route did not exist, before anything of the body is read.
            return JSONResponse({"detail": "Not Found"}, 404)
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > BODY_MAX:
            return answer("ASSIST-ERASURE-REQUEST", 413)
        body = await request.body()
        if len(body) > BODY_MAX:
            return answer("ASSIST-ERASURE-REQUEST", 413)
        try:
            ce = inlet.receive(body, dict(request.headers))
        except InletError as exc:
            return answer(exc.code, 401)
        if ce is None:
            return answer("ASSIST-INLET-REPLAY", 409)
        try:
            wanted = decode_request(ce)
        except ErasureRequestError:
            return answer("ASSIST-ERASURE-REQUEST", 422)
        if state.erasure is None:
            return answer(OFF, 200)
        cid = correlation_id(request.headers.get(HEADER))
        try:
            seq = write_line(state.erasure, wanted, correlation_id=cid)
        except (JournalError, OSError):
            return answer("ASSIST-ERASURE-JOURNAL", 503)
        return answer(WRITTEN, 200, seq=seq)

    app.add_api_route(PATH, take, methods=["POST"], include_in_schema=False)
