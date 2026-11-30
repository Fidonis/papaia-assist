"""Confirmation of a question of the assistant (SE-26).

A "yes" counts as an instruction of the principal for exactly the values
shown in the question, once, and only from the principal. On a channel of at
least medium trust it executes in the own area; from mail (low trust) it gives
a draft. Any answer that is not a plain yes changes nothing and leads to a new
proposal.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.core.gate import Outcome
from app.core.trust import Trust

_YES = re.compile(r"^\s*(?:ja|yes|ok|okay|passt|gerne|bitte)\s*[.!]?\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Answer:
    outcome: Outcome
    action: str
    values: dict[str, Any]


@dataclass
class PendingQuestions:
    _open: dict[str, tuple[str, str, dict[str, Any]]] = field(default_factory=dict)

    def ask(self, person: str, *, action: str, values: dict[str, Any]) -> str:
        qid = uuid.uuid4().hex
        self._open[qid] = (person, action, dict(values))
        return qid

    def answer(self, person: str, qid: str, text: str, *, trust: Trust) -> Answer:
        owner, action, values = self._open[qid]
        if owner != person:
            raise PermissionError("only the principal answers the question")
        del self._open[qid]
        if not _YES.match(text):
            return Answer(Outcome.PROPOSE, action, values)
        if trust < Trust.MEDIUM:
            return Answer(Outcome.DRAFT, action, values)
        return Answer(Outcome.EXECUTE, action, values)
