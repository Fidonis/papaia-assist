"""Signed cards of the assistants, only within the installation (AR-11, FA-45).

Each assistant publishes a card at the well-known path of the Agent2Agent
protocol. The installation signs the cards with its own Ed25519 key; a card
that does not verify, or that names another installation, is not accepted.
For the knowledge map each assistant is an entry of kind `agent` with the
roles a caller must hold to find it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

WELL_KNOWN = "/.well-known/agent-card.json"


class PeerError(PermissionError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PeerCard:
    assistant: str
    principal: str
    installation: str
    endpoint: str
    intents: tuple[str, ...]
    roles: tuple[str, ...]

    def body(self) -> dict[str, Any]:
        return {
            "name": self.assistant,
            "url": self.endpoint,
            "installation": self.installation,
            "principal": self.principal,
            "skills": [{"id": i} for i in self.intents],
            "roles": list(self.roles),
        }

    @classmethod
    def from_body(cls, b: dict[str, Any]) -> PeerCard:
        return cls(
            str(b["name"]),
            str(b["principal"]),
            str(b["installation"]),
            str(b["url"]),
            tuple(str(s["id"]) for s in b["skills"]),
            tuple(str(r) for r in b["roles"]),
        )


def _canon(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


@dataclass(frozen=True)
class SignedCard:
    body: dict[str, Any]
    signature: bytes

    def with_body(self, body: dict[str, Any]) -> SignedCard:
        return SignedCard(body, self.signature)


class CardSigner:
    def __init__(self, installation: str, key: Ed25519PrivateKey) -> None:
        self.installation = installation
        self._key = key

    @classmethod
    def generate(cls, installation: str) -> CardSigner:
        return cls(installation, Ed25519PrivateKey.generate())

    @property
    def public_key(self) -> Ed25519PublicKey:
        return self._key.public_key()

    def sign(self, card: PeerCard) -> SignedCard:
        body = card.body()
        return SignedCard(body, self._key.sign(_canon(body)))


@dataclass
class CardRegistry:
    installation: str
    public_key: Ed25519PublicKey
    _cards: dict[str, PeerCard] = field(default_factory=dict)

    def add(self, signed: SignedCard) -> PeerCard:
        try:
            self.public_key.verify(signed.signature, _canon(signed.body))
        except InvalidSignature:
            raise PeerError(
                "the card is not signed by this installation", "ASSIST-PEER-CARD"
            ) from None
        card = PeerCard.from_body(signed.body)
        if card.installation != self.installation:
            raise PeerError("the card belongs to another installation", "ASSIST-PEER-OUTSIDE")
        self._cards[card.assistant] = card
        return card

    def get(self, assistant: str) -> PeerCard:
        card = self._cards.get(assistant)
        if card is None:
            raise PeerError("no assistant of this installation", "ASSIST-PEER-OUTSIDE")
        return card


def provider_entry(card: PeerCard) -> dict[str, Any]:
    """Entry for `knowledge.providers` in the knowledge map (KM-07)."""
    return {
        "kind": "agent",
        "id": f"assist:{card.assistant}",
        "roles": list(card.roles),
        "endpoint": card.endpoint,
        "intents": list(card.intents),
    }


def find_agent(
    entries: Iterable[dict[str, Any]], *, caller_roles: frozenset[str]
) -> list[dict[str, Any]]:
    return [e for e in entries if e.get("kind") == "agent" and set(e["roles"]) <= caller_roles]
