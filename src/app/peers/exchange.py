"""Exchange between assistants of one installation (SE-30, SE-31, SE-33, SE-34).

Only the assistants' own endpoint carries it, never a chat channel. The
caller proves its identity with a token of the identity service; the
receiver accepts only senders with a signed card of the installation. Only
typed intents with a checked schema are allowed; free text is bounded,
counts as foreign content and is never used. Call depth is at most two; a
correlation id spans all parties; each counterpart has a rate limit, and a
correlation that keeps bouncing breaks off. Both sides record the exchange.
"""

from __future__ import annotations

import time
import uuid
from collections import Counter, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Any

import jsonschema

from app.core.reader import ForeignText
from app.peers.card import CardRegistry, PeerCard, PeerError
from app.peers.planning import HoldBook
from app.peers.reveal import CalendarEntry, RevealRule, answer_availability

__all__ = ["MAX_DEPTH", "ExchangeLog", "PeerEndpoint", "PeerError", "PeerRequest", "call"]

MAX_DEPTH = 2
PER_PEER_PER_HOUR = 20
PER_CORRELATION = 6
_STAMP = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$"}
_NOTE = {"type": "string", "maxLength": 200}
_MIN = {"type": "integer", "minimum": 5, "maximum": 600}


def _obj(required: list[str], **props: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": props,
    }


SCHEMAS: MappingProxyType[str, dict[str, Any]] = MappingProxyType(
    {
        "availability.ask": _obj(
            ["from", "to", "minutes"], **{"from": _STAMP}, to=_STAMP, minutes=_MIN, note=_NOTE
        ),
        "time.hold": _obj(["start", "minutes"], start=_STAMP, minutes=_MIN, note=_NOTE),
        "appointment.propose": _obj(
            ["start", "minutes", "subject"],
            start=_STAMP,
            minutes=_MIN,
            subject={"type": "string", "maxLength": 120},
            note=_NOTE,
        ),
    }
)


@dataclass(frozen=True)
class PeerRequest:
    intent: str
    sender: str
    receiver: str
    correlation: str
    depth: int
    body: dict[str, Any]


@dataclass
class Exchange:
    id: str
    correlation: str
    intent: str
    sender: str
    receiver: str
    sender_principal: str
    receiver_principal: str
    asked: dict[str, Any]
    answer: dict[str, Any] | None
    sides: set[str] = field(default_factory=set)


@dataclass
class ExchangeLog:
    entries: list[Exchange] = field(default_factory=list)

    def record(self, x: Exchange, side: str) -> None:
        if x not in self.entries:
            self.entries.append(x)
        x.sides.add(side)

    def view_for(self, person: str) -> list[Exchange]:
        return [
            x
            for x in self.entries
            if (person == x.sender_principal and "sender" in x.sides)
            or (person == x.receiver_principal and "receiver" in x.sides)
        ]


@dataclass
class PeerEndpoint:
    card: PeerCard
    registry: CardRegistry
    authenticate: Callable[[str], str]
    calendar: Callable[[], list[CalendarEntry]]
    rule: RevealRule
    log: ExchangeLog
    peers: dict[str, PeerEndpoint]
    issue_token: Callable[[], str] | None = None
    holds: HoldBook = field(default_factory=HoldBook)
    clock: Callable[[], float] = time.monotonic
    now: Callable[[], datetime] = datetime.now
    proposals: list[dict[str, Any]] = field(default_factory=list)
    _seen: dict[str, deque[float]] = field(default_factory=dict)
    _corr: Counter[str] = field(default_factory=Counter)

    def receive(self, req: PeerRequest, *, token: str) -> dict[str, Any]:
        return self._receive(req, token=token)[0]

    def _check(self, req: PeerRequest, token: str) -> PeerCard:
        try:
            ident = self.authenticate(token) if token else ""
        except Exception:  # noqa: BLE001 - any failure of the proof is a refusal
            ident = ""
        if not ident or ident != req.sender or req.receiver != self.card.assistant:
            raise PeerError("the caller's proof does not match", "ASSIST-PEER-AUTH")
        sender = self.registry.get(req.sender)
        if req.intent not in self.card.intents or req.intent not in SCHEMAS:
            raise PeerError(f"intent {req.intent!r} is not offered", "ASSIST-PEER-INTENT")
        try:
            jsonschema.validate(req.body, SCHEMAS[req.intent])
        except jsonschema.ValidationError:
            raise PeerError("the request does not match the schema", "ASSIST-PEER-SCHEMA") from None
        if not 1 <= req.depth <= MAX_DEPTH:
            raise PeerError("call depth above two", "ASSIST-PEER-DEPTH")
        now = self.clock()
        seen = self._seen.setdefault(req.sender, deque())
        while seen and now - seen[0] > 3600:  # noqa: PLR2004
            seen.popleft()
        if len(seen) >= PER_PEER_PER_HOUR:
            raise PeerError("rate limit for this counterpart", "ASSIST-PEER-RATE")
        if self._corr[req.correlation] >= PER_CORRELATION:
            raise PeerError("the exchange keeps bouncing", "ASSIST-PEER-LOOP")
        seen.append(now)
        self._corr[req.correlation] += 1
        return sender

    def _receive(self, req: PeerRequest, *, token: str) -> tuple[dict[str, Any], Exchange]:
        sender = self._check(req, token)
        body = {k: (ForeignText(v) if k in ("note", "subject") else v) for k, v in req.body.items()}
        answer = self._answer(req.intent, body, req.sender)
        x = Exchange(
            uuid.uuid4().hex,
            req.correlation,
            req.intent,
            req.sender,
            req.receiver,
            sender.principal,
            self.card.principal,
            {k: v for k, v in req.body.items() if k != "note"},
            answer,
        )
        self.log.record(x, "receiver")
        return answer, x

    def _answer(self, intent: str, body: Mapping[str, Any], sender: str) -> dict[str, Any]:
        if intent == "availability.ask":
            return {"slots": answer_availability(self.calendar(), dict(body), self.rule)}
        if intent == "time.hold":
            h = self.holds.hold(str(body["start"]), int(body["minutes"]), by=sender, now=self.now())
            return {"held": True, "until": h.expires.isoformat(timespec="minutes")}
        # appointment.propose: the person decides; nothing is entered.
        self.proposals.append(
            {
                "from": sender,
                "start": body["start"],
                "minutes": body["minutes"],
                "subject": body["subject"],
            }
        )
        return {"received": True}


def call(
    sender: PeerEndpoint,
    receiver: PeerEndpoint,
    intent: str,
    body: dict[str, Any],
    *,
    correlation: str | None = None,
    depth: int = 1,
) -> dict[str, Any]:
    target = sender.registry.get(receiver.card.assistant)
    if sender.issue_token is None:
        raise PeerError("no identity to call with", "ASSIST-PEER-AUTH")
    req = PeerRequest(
        intent,
        sender.card.assistant,
        target.assistant,
        correlation or uuid.uuid4().hex,
        depth,
        body,
    )
    answer, x = receiver._receive(req, token=sender.issue_token())  # noqa: SLF001
    sender.log.record(x, "sender")
    return answer
