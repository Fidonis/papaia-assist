"""Stand-in of OpenBao Transit: encrypt and decrypt with associated data."""

from __future__ import annotations

import base64
import json
import os

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.auth.transit import TransitSealer


class StandInTransit:
    """encrypt/decrypt with associated data, as Transit does for aes256-gcm96."""

    def __init__(self) -> None:
        self.key = AESGCM.generate_key(bit_length=256)
        self.token = "t-ok"
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("X-Vault-Token") != self.token:
            return httpx.Response(403, json={"errors": ["permission denied"]})
        body = json.loads(request.content)
        aad = base64.b64decode(body.get("associated_data", ""))
        op = request.url.path.split("/")[3]
        self.calls.append(op)
        if op == "encrypt":
            nonce = os.urandom(12)
            ct = AESGCM(self.key).encrypt(nonce, base64.b64decode(body["plaintext"]), aad)
            return httpx.Response(
                200,
                json={"data": {"ciphertext": "vault:v1:" + base64.b64encode(nonce + ct).decode()}},
            )
        raw = base64.b64decode(body["ciphertext"].removeprefix("vault:v1:"))
        try:
            plain = AESGCM(self.key).decrypt(raw[:12], raw[12:], aad)
        except Exception:  # noqa: BLE001 - Transit answers 400
            return httpx.Response(400, json={"errors": ["cipher: message authentication failed"]})
        return httpx.Response(200, json={"data": {"plaintext": base64.b64encode(plain).decode()}})


def sealer(t: StandInTransit) -> TransitSealer:
    http = httpx.AsyncClient(transport=httpx.MockTransport(t.handler), base_url="http://bao")
    return TransitSealer(http, token=t.token, key="assist-gate")
