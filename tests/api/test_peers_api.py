"""The peers endpoint over HTTP (AR-11, SE-30)."""

from __future__ import annotations

import base64

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.peers.card import WELL_KNOWN, CardSigner
from app.services.peers_api import create_peer_app

from .asgi import Client


def _client() -> tuple[Client, Ed25519PublicKey]:
    from guarantee.test_peers import INST, card, setup  # noqa: PLC0415

    _, eps, _ = setup()
    signer = CardSigner.generate(INST)
    cards = {"vera": signer.sign(card("vera", "anna"))}
    return Client(create_peer_app(eps, cards)), signer.public_key


BODY = {
    "intent": "availability.ask",
    "sender": "mira",
    "correlation": "c1",
    "depth": 1,
    "body": {"from": "2026-11-24T00:00", "to": "2026-11-25T00:00", "minutes": 30},
}


@pytest.mark.req("AR-11")
def test_card_is_served_at_the_well_known_path_and_verifies() -> None:
    c, pub = _client()
    r = c.get("/peers/vera" + WELL_KNOWN)
    assert r.status_code == 200
    data = r.json()
    sig = base64.b64decode(data.pop("signature"))
    from app.peers.card import _canon  # noqa: PLC0415

    pub.verify(sig, _canon(data))


@pytest.mark.req("AR-11", "SE-30")
def test_intent_over_http_needs_the_callers_token() -> None:
    c, _ = _client()
    assert c.post("/peers/vera", json=BODY).status_code == 401
    assert (
        c.post("/peers/vera", json=BODY, headers={"Authorization": "Bearer tok:theo"}).status_code
        == 401
    )
    r = c.post("/peers/vera", json=BODY, headers={"Authorization": "Bearer tok:mira"})
    assert r.status_code == 200 and "slots" in r.json()["result"]
    r = c.post(
        "/peers/vera",
        json={**BODY, "intent": "mail.send"},
        headers={"Authorization": "Bearer tok:mira"},
    )
    assert r.status_code == 422 and r.json()["code"] == "ASSIST-PEER-INTENT"
