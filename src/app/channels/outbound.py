"""Sending with an idempotency key (FA-06, NF-08, DS-02).

Every outgoing message has a key derived from case and step. A refusal
before delivery may be retried; an unclear outcome (timeout, lost answer)
puts the step into `needs_review` and is never sent again automatically
(Flow ADR 0006). Messages of the assistant carry a machine-readable mark.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

MARK = {"X-AI-Generated": "assistant"}


class SendOutcome(Enum):
    SENT = "sent"
    RETRY = "retry"
    NEEDS_REVIEW = "needs_review"


class Sender(Protocol):
    def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str: ...


@dataclass
class Outbox:
    _state: dict[str, SendOutcome] = field(default_factory=dict)

    def state(self, key: str) -> SendOutcome | None:
        return self._state.get(key)

    def send(self, channel: Sender, *, room: str, text: str, key: str) -> SendOutcome:
        known = self._state.get(key)
        if known in (SendOutcome.SENT, SendOutcome.NEEDS_REVIEW):
            return known
        try:
            channel.send(room, text, key, dict(MARK))
        except ConnectionError:
            self._state[key] = SendOutcome.RETRY  # refused before delivery
            return SendOutcome.RETRY
        except Exception:  # noqa: BLE001 - any unclear outcome stops resending
            self._state[key] = SendOutcome.NEEDS_REVIEW
            return SendOutcome.NEEDS_REVIEW
        self._state[key] = SendOutcome.SENT
        return SendOutcome.SENT
