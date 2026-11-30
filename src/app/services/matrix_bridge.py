"""Channel provider process for Matrix (AR-01, AR-08, FA-01, FA-02, NF-01).

It holds the Matrix account of the assistant; the core never sees its token.

- Long-polls the homeserver; the first sync only sets the position, so history
  before the start is never read.
- Accepts room invitations only from linked persons (SE-06).
- Drops messages that do not address the assistant before they leave the
  process (FA-02); for the rest it shows the typing indicator (NF-01) and
  posts a signed event with the room's members and the sender's direct room
  to the core's inlet.
- Sends what the core asks for through `/send`, signed by the core and
  checked like an inlet event; the key is the Matrix transaction id, so the
  homeserver drops a repeat (FA-06).
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Callable, Coroutine, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, Protocol
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.channels.addressing import Addressing
from app.channels.codec import DirectRoom, decode_send, decode_typing_off, encode_event
from app.channels.contract import ChannelEvent, ContractError
from app.channels.inbound import InboundFilter, RoomSettings
from app.channels.matrix import MatrixProvider
from app.channels.outbound import MARK
from app.services.inlet import Inlet, InletError

# Why an enabled Matrix channel does not start (ASS-43, ADR 0060).
NO_LINKS = "ASSIST-MATRIX-NO-LINKS"


class Provider(Protocol):
    own_id: str
    instance: str

    def members(self, room: str) -> set[str]: ...

    def invite_only(self, room: str) -> bool: ...

    def typing(self, room: str, *, seconds: int = 30) -> None: ...

    def stop_typing(self, room: str) -> None: ...

    def join(self, room: str) -> None: ...

    def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str: ...


class Bridge:
    def __init__(
        self,
        provider: Provider,
        *,
        name: str,
        linked: frozenset[str],
        post: Callable[[dict[str, Any]], None],
        source: str = "matrix://dev",
    ) -> None:
        self.p, self.linked, self.post, self.source = provider, linked, post, source
        self.filter = InboundFilter(Addressing(provider.own_id, (name,)))
        self.dm_rooms: dict[str, str] = {}

    def _is_direct(self, room: str, person: str) -> tuple[bool, set[str]]:
        """Direct: exactly the person and the assistant, joined or invited, and
        nobody can join without an invitation. Read anew on every event."""
        members = self.p.members(room)
        return members == {person, self.p.own_id} and self.p.invite_only(room), members

    def discover(self, rooms: Iterable[str]) -> None:
        """Find the direct rooms: exactly one linked person and the assistant."""
        for room in rooms:
            others = self.p.members(room) - {self.p.own_id}
            if len(others) == 1 and others <= self.linked:
                person = next(iter(others))
                if self._is_direct(room, person)[0]:
                    self.dm_rooms[person] = room

    def _direct_room(self, person: str) -> DirectRoom | None:
        room = self.dm_rooms.get(person)
        if room is None:
            return None
        ok, members = self._is_direct(room, person)
        if not ok:  # someone joined or was invited: no longer a direct room
            del self.dm_rooms[person]
            return None
        return DirectRoom(room, tuple(sorted(members)))

    def invited(self, invites: Iterable[tuple[str, str]]) -> None:
        for room, inviter in invites:
            if inviter in self.linked:
                self.p.join(room)

    def handle(self, events: Iterable[ChannelEvent]) -> None:
        for e in events:
            if e.kind != "message":
                continue
            direct, members = self._is_direct(e.room, e.sender_id)
            if direct and e.sender_id in self.linked:
                self.dm_rooms[e.sender_id] = e.room
            accepted = self.filter.accept(replace(e, direct=direct), RoomSettings())
            if accepted is None:
                continue
            self.p.typing(e.room)
            self.post(
                encode_event(
                    accepted,
                    source=self.source,
                    members=tuple(sorted(members)),
                    dm=self._direct_room(e.sender_id),
                )
            )


def bridge_app(
    provider: Provider,
    *,
    core_source: str,
    secret: str,
    background: Callable[[], Coroutine[Any, Any, None]] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(background()) if background is not None else None
        yield
        if task is not None:
            task.cancel()

    app = FastAPI(
        title="assist-channel-matrix",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    inlet = Inlet({core_source: secret})
    # A repeated request gets the outcome of the first one: never "sent" for an
    # answer that did not go out. Unknown (after a restart): needs review.
    outcomes: dict[str, tuple[int, str]] = {}

    def answer(key: str, status: int, code: str) -> Response:
        outcomes[key] = (status, code)
        if len(outcomes) > 10000:  # noqa: PLR2004 - bounded memory
            outcomes.pop(next(iter(outcomes)))
        return JSONResponse({"code": code}, status)

    async def send(request: Request) -> Response:
        body = await request.body()
        try:
            ce = inlet.receive(body, dict(request.headers))
            if ce is None:
                status, code = outcomes.get(
                    str(json.loads(body).get("id", "")), (409, "ASSIST-INLET-REPLAY")
                )
                return JSONResponse({"code": code}, status)
            room, text, key = decode_send(ce)
        except InletError as exc:
            return JSONResponse({"code": exc.code}, 401)
        except ContractError as exc:
            return JSONResponse({"code": exc.code}, 422)
        try:
            await asyncio.to_thread(provider.send, room, text, key, dict(MARK))
        except ConnectionError:
            return answer(key, 503, "ASSIST-CHANNEL-NOT-DELIVERED")
        except Exception:  # noqa: BLE001 - the outcome is unclear: never resend
            return answer(key, 504, "ASSIST-CHANNEL-UNCLEAR")
        return answer(key, 200, "ASSIST-CHANNEL-SENT")

    async def typing_off(request: Request) -> Response:
        """The core found nothing to say in the room, e.g. it is muted (FA-03)."""
        try:
            ce = inlet.receive(await request.body(), dict(request.headers))
            if ce is None:
                return JSONResponse({"code": "ASSIST-INLET-REPLAY"}, 409)
            room = decode_typing_off(ce)
        except InletError as exc:
            return JSONResponse({"code": exc.code}, 401)
        except ContractError as exc:
            return JSONResponse({"code": exc.code}, 422)
        try:
            await asyncio.to_thread(provider.stop_typing, room)
        except Exception:  # noqa: BLE001 - the indicator ends by itself after its timeout
            return JSONResponse({"code": "ASSIST-CHANNEL-NOT-DELIVERED"}, 503)
        return JSONResponse({"code": "ASSIST-CHANNEL-SENT"}, 200)

    app.add_api_route("/send", send, methods=["POST"])
    app.add_api_route("/typing", typing_off, methods=["POST"])
    return app


class LiveMatrix(MatrixProvider):
    """`MatrixProvider` plus joining and the raw invitations of a sync."""

    def members(self, room: str) -> set[str]:
        # Invited persons count: they can read the room's history once they join.
        r = self.client.get(f"/_matrix/client/v3/rooms/{quote(room, safe='')}/members")
        r.raise_for_status()
        return {
            str(ev["state_key"])
            for ev in r.json().get("chunk", [])
            if ev.get("content", {}).get("membership") in ("join", "invite")
        }

    def invite_only(self, room: str) -> bool:
        r = self.client.get(
            f"/_matrix/client/v3/rooms/{quote(room, safe='')}/state/m.room.join_rules"
        )
        # Without a readable rule the room does not count as closed.
        return r.status_code == httpx.codes.OK and r.json().get("join_rule") == "invite"

    def join(self, room: str) -> None:
        self.client.post(
            f"/_matrix/client/v3/join/{quote(room, safe='')}", json={}
        ).raise_for_status()

    def joined_rooms(self) -> list[str]:
        r = self.client.get("/_matrix/client/v3/joined_rooms")
        r.raise_for_status()
        return [str(x) for x in r.json().get("joined_rooms", [])]

    def sync(self, since: str | None) -> tuple[str, list[ChannelEvent], list[tuple[str, str]]]:
        r = self.client.get(
            "/_matrix/client/v3/sync",
            params={"timeout": 25000, **({"since": since} if since else {})},
            timeout=40,
        )
        r.raise_for_status()
        body = r.json()
        events = []
        for room, data in body.get("rooms", {}).get("join", {}).items():
            for raw in data.get("timeline", {}).get("events", []):
                ev = self._event(room, raw)
                if ev is not None:
                    events.append(ev)
        invites = []
        for room, data in body.get("rooms", {}).get("invite", {}).items():
            for raw in data.get("invite_state", {}).get("events", []):
                if raw.get("type") == "m.room.member" and raw.get("state_key") == self.own_id:
                    invites.append((room, str(raw.get("sender", ""))))
        return str(body["next_batch"]), events, invites


async def run(provider: LiveMatrix, bridge: Bridge) -> None:
    since, _, invites = await asyncio.to_thread(provider.sync, None)  # position only
    bridge.invited(invites)
    bridge.discover(await asyncio.to_thread(provider.joined_rooms))
    while True:
        since, events, invites = await asyncio.to_thread(provider.sync, since)
        bridge.invited(invites)
        await asyncio.to_thread(bridge.handle, events)


def enabled(env: Mapping[str, str]) -> bool:
    """The Matrix channel is an option of the operator (ASS-43, SOLL; ADR 0048).

    Off unless `ASSIST_MATRIX_ENABLED` is `on`: the process then neither starts
    nor reaches the homeserver. Any other value than `on` or `off` is refused.
    """
    value = env.get("ASSIST_MATRIX_ENABLED", "") or "off"
    if value not in ("on", "off"):
        raise SystemExit("ASSIST_MATRIX_ENABLED must be on or off")
    return value == "on"


def main() -> int:
    if not enabled(os.environ):
        raise SystemExit("the Matrix channel is off; set ASSIST_MATRIX_ENABLED=on to start it")
    # The core answers an event only for the person it names (ADR 0060), and a
    # Matrix account belongs to a person only through a link the platform keeps
    # (ASS-43). This version keeps no such links, so the channel would serve
    # nobody; it does not start instead of accepting rooms of anyone.
    raise SystemExit(f"{NO_LINKS}: the Matrix channel needs account links of the platform")


if __name__ == "__main__":
    raise SystemExit(main())
