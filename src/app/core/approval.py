"""Approval in chat, path B (SE-22).

The gate builds a card from the bound parameters; the decision is bound to
the hash of exactly the parameters shown. Only the person the card is for
decides, only in a channel of at least medium trust that attributes the
confirmation to a person, and in plain text channels only with a one-time
code. Changed parameters are a new card. Free-form mail to externals over
this path is off unless the organisation switches it on. No action type of
the assistant reaches `decide`; it is called only from the inbound path of a
person's confirmation (`app/channels/approval_inbound.py`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from app.core.trust import Trust

MAX_CODE_TRIES = 3


class ApprovalError(PermissionError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def params_hash(action: str, params: dict[str, Any]) -> str:
    canon = json.dumps(
        {"action": action, "params": params},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canon.encode()).hexdigest()


@dataclass(frozen=True)
class Card:
    id: str
    person: str
    action: str
    shown: MappingProxyType[str, Any]
    hash: str
    code: str


@dataclass(frozen=True)
class Decision:
    card: str
    approved: bool
    hash: str
    person: str


@dataclass
class ChatApprovals:
    free_text_external: bool = False
    _open: dict[str, Card] = field(default_factory=dict)
    _tries: dict[str, int] = field(default_factory=dict)

    def card(
        self, person: str, action: str, params: dict[str, Any], *, free_text: bool = False
    ) -> Card:
        if free_text and action == "mail.send_external" and not self.free_text_external:
            raise ApprovalError(
                "free-form mail to externals needs the sign-in approval",
                "ASSIST-APPROVAL-PATH-B-OFF",
            )
        h = params_hash(action, params)
        cid = hashlib.sha256(f"{person}\n{h}\n{secrets.token_hex(8)}".encode()).hexdigest()[:20]
        c = Card(
            cid,
            person,
            action,
            MappingProxyType(json.loads(json.dumps(params))),
            h,
            f"{secrets.randbelow(10**6):06d}",
        )
        self._open[cid] = c
        return c

    def decide(
        self,
        card_id: str,
        *,
        person: str,
        trust: Trust,
        attributed: bool,
        shown_hash: str,
        approve: bool = True,
        text_only: bool = False,
        code: str | None = None,
    ) -> Decision:
        c = self._open.get(card_id)
        if c is None:
            raise ApprovalError("the card is unknown or already decided", "ASSIST-APPROVAL-UNKNOWN")
        if person != c.person:
            raise ApprovalError("only the person asked can decide", "ASSIST-APPROVAL-PERSON")
        if trust < Trust.MEDIUM or not attributed:
            raise ApprovalError("this channel cannot carry an approval", "ASSIST-APPROVAL-CHANNEL")
        if not hmac.compare_digest(shown_hash, c.hash):
            raise ApprovalError(
                "the parameters changed; a new task is needed", "ASSIST-APPROVAL-HASH"
            )
        if text_only and not hmac.compare_digest(code or "", c.code):
            self._tries[card_id] = self._tries.get(card_id, 0) + 1
            if self._tries[card_id] >= MAX_CODE_TRIES:
                del self._open[card_id]
            raise ApprovalError("the one-time code does not match", "ASSIST-APPROVAL-CODE")
        del self._open[card_id]
        return Decision(card_id, approve, c.hash, person)
