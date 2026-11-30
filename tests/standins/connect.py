"""Stand-in of the platform's connection registry (papaia ADR 0021).

Answers the two service calls the module uses and seals credentials the way
the registry does (hand-over v3: HPKE after RFC 9180 with ML-KEM-1024+P-384,
HKDF-SHA384, AES-256-GCM; sealed claims with destination, nonce and expiry).
What passes here is checked against a stand-in, not on a live registry;
tests/live/test_connect_live.py runs against the real one.
"""

from __future__ import annotations

import base64
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric import ec, mlkem

CONTEXT = b"papaia-connect/hand-over/v3"
SUITE = hpke.Suite(hpke.KEM.MLKEM1024_P384, hpke.KDF.HKDF_SHA384, hpke.AEAD.AES_256_GCM)
MLKEM_BYTES = 1568


def seal(
    claims: dict[str, Any], recipient_b64: str, reference: str, service: str
) -> dict[str, str]:
    raw = base64.b64decode(recipient_b64)
    recipient = hpke.MLKEM1024P384PublicKey(
        mlkem.MLKEM1024PublicKey.from_public_bytes(raw[:MLKEM_BYTES]),
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), raw[MLKEM_BYTES:]),
    )
    info = CONTEXT + b"\x00" + reference.encode() + b"\x00" + service.encode()
    sealed = SUITE.encrypt(json.dumps(claims, sort_keys=True).encode(), recipient, info=info)
    return {
        "suite": "hpke-mlkem1024-p384-hkdf-sha384-aes-256-gcm",
        "ciphertext": base64.b64encode(sealed).decode(),
    }


@dataclass
class StandInRegistry:
    service: str = "assist"
    token: str = "svc-token"
    # account id -> (person, description without secret, secret values)
    accounts: dict[str, tuple[str, dict[str, Any], dict[str, str]]] = field(default_factory=dict)
    uses: list[tuple[str, str]] = field(default_factory=list)
    # Persons of the gate tokens that called (ADR 0027).
    by_person: list[str] = field(default_factory=list)
    # Attacks a test can switch on: a host changed in the clear part, a nonce
    # of another call, an expired seal.
    clear_host: str | None = None
    nonce_override: str | None = None
    lifetime_s: int = 60

    def add(
        self,
        person: str,
        *,
        host: str = "mail.example.test",
        port: int = 993,
        tls: bool = True,
        protocol: str = "imap",
        username: str = "anna",
        password: str = "pw-1",
        path: str = "",
    ) -> str:
        aid = secrets.token_hex(8)
        desc = {
            "id": aid,
            "label": "Postfach",
            "username": username,
            "path": path,
            "owner": f"person:{person}",
            "services": [self.service],
            "target": {
                "id": "t1",
                "protocol": protocol,
                "host": host,
                "port": port,
                "tls": tls,
                "max_class": "personal",
                "state": "approved",
            },
        }
        self.accounts[aid] = (person, desc, {"password": password, "username": username})
        return aid

    def _on_behalf(self, auth: str) -> str | None:
        """The person of a gate's token for the registry (signature not checked here)."""
        import jwt  # noqa: PLC0415

        try:
            claims = jwt.decode(auth.removeprefix("Bearer "), options={"verify_signature": False})
        except jwt.PyJWTError:
            return None
        if claims.get("aud") == "papaia-connect" and claims.get("azp") == "assist-gate":
            return str(claims["sub"])
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        person_token = self._on_behalf(auth)
        if auth != f"Bearer {self.token}" and person_token is None:
            return httpx.Response(401, json={"code": "CONNECT-UNAUTHENTICATED"})
        if person_token is not None and request.content:
            named = json.loads(request.content).get("person")
            if named not in (None, "", person_token):
                return httpx.Response(403, json={"code": "CONNECT-FORBIDDEN"})
            self.by_person.append(person_token)
        if request.method == "POST" and request.url.path == "/api/v1/use/accounts":
            query = json.loads(request.content)
            person, protocol = query.get("person"), query.get("protocol")
            found = [
                self._clear(d)
                for p, d, _ in self.accounts.values()
                if p == person and (protocol is None or d["target"]["protocol"] == protocol)
            ]
            return httpx.Response(200, json={"accounts": found})
        if request.method == "POST" and request.url.path == "/api/v1/use":
            body = json.loads(request.content)
            entry = self.accounts.get(body["account"])
            if entry is None:
                return httpx.Response(404, json={"code": "CONNECT-NOT-FOUND"})
            person, desc, values = entry
            if person != body["person"]:
                return httpx.Response(403, json={"code": "CONNECT-NOT-ALLOWED"})
            self.uses.append((body["person"], body["account"]))
            ref = secrets.token_urlsafe(32)
            now = int(time.time())
            claims = {
                "account": body["account"],
                "person": person,
                "service": self.service,
                "client_nonce": self.nonce_override or body["client_nonce"],
                "target": {k: desc["target"][k] for k in ("protocol", "host", "port", "tls")}
                | {"path": desc["path"]},
                "values": values,
                "iat": now,
                "exp": now + self.lifetime_s,
            }
            return httpx.Response(
                200,
                json={
                    "reference": ref,
                    "sealed": seal(claims, body["public_key"], ref, self.service),
                    **self._clear(desc),
                },
            )
        return httpx.Response(404, json={"code": "CONNECT-NOT-FOUND"})

    def _clear(self, desc: dict[str, Any]) -> dict[str, Any]:
        """The clear part of an answer, as a party on the path may have changed it."""
        if self.clear_host is None:
            return desc
        return {**desc, "target": {**desc["target"], "host": self.clear_host}}

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler), base_url="http://r")


@dataclass
class StandInPersonRegistry:
    """The person side of the registry: what the page "Connections" calls."""

    persons: dict[str, str] = field(default_factory=lambda: {"t-anna": "anna"})
    targets: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "id": "t-imap",
                "protocol": "imap",
                "host": "mail.example.test",
                "port": 993,
                "state": "approved",
            },
            {
                "id": "t-cal",
                "protocol": "caldav",
                "host": "dav.example.test",
                "port": 443,
                "state": "approved",
            },
        ]
    )
    accounts: dict[str, dict[str, Any]] = field(default_factory=dict)
    secrets: dict[str, dict[str, str]] = field(default_factory=dict)
    services: tuple[str, ...] = ("assist", "flow")

    def _who(self, token: str) -> str:
        from app.connectors.connect import ConnectError  # noqa: PLC0415

        if token not in self.persons:
            raise ConnectError("CONNECT-UNAUTHENTICATED")
        return self.persons[token]

    async def installed(self, token: str) -> list[str]:
        self._who(token)
        return list(self.services)

    async def approved_targets(self, token: str) -> list[dict[str, Any]]:
        self._who(token)
        return [t for t in self.targets if t["state"] == "approved"]

    async def my_accounts(self, token: str) -> list[dict[str, Any]]:
        who = self._who(token)
        return [a for a in self.accounts.values() if a["owner"] == f"person:{who}"]

    async def add_account(self, token: str, body: dict[str, Any]) -> dict[str, Any]:
        from app.connectors.connect import ConnectError  # noqa: PLC0415

        who = self._who(token)
        target = next((t for t in self.targets if t["id"] == body.get("target")), None)
        if target is None:
            raise ConnectError("CONNECT-TARGET-NOT-APPROVED")
        if not body.get("label") or not body.get("username"):
            raise ConnectError("CONNECT-INVALID")
        aid = secrets.token_hex(16)
        account = {
            "id": aid,
            "label": body["label"],
            "username": body["username"],
            "path": body.get("path", ""),
            "owner": f"person:{who}",
            "services": list(body.get("services") or self.services),
            "target": target,
        }
        self.accounts[aid] = account
        self.secrets[aid] = dict(body["secret"])
        return account

    async def set_services(self, token: str, account: str, services: list[str]) -> None:
        from app.connectors.connect import ConnectError  # noqa: PLC0415

        who = self._who(token)
        a = self.accounts.get(account)
        if a is None or a["owner"] != f"person:{who}":
            raise ConnectError("CONNECT-NOT-FOUND")
        a["services"] = sorted(services)

    async def delete_account(self, token: str, account: str) -> None:
        from app.connectors.connect import ConnectError  # noqa: PLC0415

        who = self._who(token)
        a = self.accounts.get(account)
        if a is None or a["owner"] != f"person:{who}":
            raise ConnectError("CONNECT-NOT-FOUND")
        del self.accounts[account]
