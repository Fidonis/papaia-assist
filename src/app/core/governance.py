"""Governance chain (SE-52): hash-linked entries without payload.

Mandates, grants, links, levels, roles and stops are recorded here. Flow has
no HTTP interface for its chain yet (proposal in docs/upstream/papaia-flow/);
until it is accepted the module keeps its own chain with the same shape.
Entries carry facts (digests, identifiers, targets), never message or
document content. The export pseudonymises persons with a keyed hash.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from typing import Any

GENESIS = "sha256:" + "0" * 64
MAX_FACT_LENGTH = 200
PAYLOAD_KEYS = frozenset({"body", "text", "content", "message", "subject_line", "html"})


class ChainError(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    seq: int
    at: float
    kind: str
    actor: str
    subject: str
    facts: dict[str, str] = field(default_factory=dict)
    prev: str = GENESIS
    hash: str = ""


def _hash(e: Entry) -> str:
    body = {
        "seq": e.seq,
        "at": e.at,
        "kind": e.kind,
        "actor": e.actor,
        "subject": e.subject,
        "facts": e.facts,
        "prev": e.prev,
    }
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


class Chain:
    def __init__(self) -> None:
        self.entries: list[Entry] = []

    def append(self, kind: str, *, actor: str, subject: str, facts: dict[str, Any]) -> Entry:
        clean: dict[str, str] = {}
        for k, v in facts.items():
            text = str(v)
            if k in PAYLOAD_KEYS or len(text) > MAX_FACT_LENGTH:
                raise ChainError(f"fact {k!r} looks like payload; the chain holds none")
            clean[k] = text
        prev = self.entries[-1].hash if self.entries else GENESIS
        e = Entry(len(self.entries), time.time(), kind, actor, subject, clean, prev)
        e = Entry(e.seq, e.at, e.kind, e.actor, e.subject, e.facts, e.prev, _hash(e))
        self.entries.append(e)
        return e

    def verify(self) -> None:
        prev = GENESIS
        for i, e in enumerate(self.entries):
            if e.seq != i or e.prev != prev or _hash(e) != e.hash:
                raise ChainError(f"chain broken at entry {i}")
            prev = e.hash

    def export(self, *, pseudonym_key: bytes) -> list[dict[str, Any]]:
        def p(value: str) -> str:
            if value.startswith(("assist:", "installation", "*")):
                return value
            return "p:" + hmac.new(pseudonym_key, value.encode(), hashlib.sha256).hexdigest()[:16]

        return [
            {
                "seq": e.seq,
                "at": e.at,
                "kind": e.kind,
                "actor": p(e.actor),
                "subject": p(e.subject),
                "facts": e.facts,
                "hash": e.hash,
            }
            for e in self.entries
        ]
