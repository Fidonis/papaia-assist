"""Client of the platform's connection registry (papaia ADR 0021; ADR 0020).

The module keeps no mail or calendar credentials of its own. It asks the
registry, with its own service token, for the accounts a person lets it use
and for the credentials of one of them. The credentials arrive sealed to a
key made for this one call (hand-over v3: HPKE after RFC 9180 as implemented
by `cryptography`, ML-KEM-1024 with P-384, HKDF-SHA384, AES-256-GCM; the HPKE
info binds the reference of the call and the service name) and are opened
only here. The sealed claims name account, person, service, the nonce of
this call, the destination and an expiry; the login takes the server only
from them, never from the clear part of the answer.

An unreachable registry is an error, never a reason to fall back to another
store (as SE-04 and Flow's T-23).
"""

from __future__ import annotations

import base64
import binascii
import json
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric import ec, mlkem
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.auth.endpoints import back_channel

CONTEXT = b"papaia-connect/hand-over/v3"
SUITE_NAME = "hpke-mlkem1024-p384-hkdf-sha384-aes-256-gcm"
SUITE = hpke.Suite(hpke.KEM.MLKEM1024_P384, hpke.KDF.HKDF_SHA384, hpke.AEAD.AES_256_GCM)
SKEW_S = 30
SEALED_MAX_BYTES = 64 * 1024
TOKEN_MARGIN_S = 30

Token = Callable[[], Awaitable[str]]


class ConnectError(Exception):
    """A refused or failed call; the code is the registry's or CONNECT-UNREACHABLE."""

    def __init__(self, code: str, *, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class AccountInfo:
    id: str
    label: str
    username: str
    protocol: str
    host: str
    port: int
    tls: bool
    path: str = ""

    @classmethod
    def of(cls, body: dict[str, Any]) -> AccountInfo:
        t = body["target"]
        return cls(
            str(body["id"]),
            str(body["label"]),
            str(body["username"]),
            str(t["protocol"]),
            str(t["host"]),
            int(t["port"]),
            bool(t["tls"]),
            str(body.get("path", "")),
        )


@dataclass(frozen=True)
class Login:
    host: str
    port: int
    tls: bool
    username: str
    password: str = field(repr=False)
    path: str = ""


def _unb64(value: Any) -> bytes:
    if not isinstance(value, str):
        raise ConnectError("CONNECT-SEALING")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ConnectError("CONNECT-SEALING") from None


def _recipient_key() -> tuple[hpke.MLKEM1024P384PrivateKey, str]:
    """A hybrid key for one call; its public half is ML-KEM-1024 raw plus the P-384 point."""
    kem = mlkem.MLKEM1024PrivateKey.generate()
    curve = ec.generate_private_key(ec.SECP384R1())
    raw = kem.public_key().public_bytes_raw() + curve.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    return hpke.MLKEM1024P384PrivateKey(kem, curve), base64.b64encode(raw).decode()


def _open(
    sealed: Any,
    private: hpke.MLKEM1024P384PrivateKey,
    reference: str,
    expect: dict[str, str],
) -> dict[str, Any]:
    if not isinstance(sealed, dict) or sealed.get("suite") != SUITE_NAME:
        raise ConnectError("CONNECT-SEALING")
    ct = _unb64(sealed.get("ciphertext"))
    if len(ct) > SEALED_MAX_BYTES:
        raise ConnectError("CONNECT-SEALING")
    info = CONTEXT + b"\x00" + reference.encode() + b"\x00" + expect["service"].encode()
    try:
        claims = json.loads(SUITE.decrypt(ct, private, info=info))
    except (InvalidTag, ValueError):
        raise ConnectError("CONNECT-SEALING") from None
    now = time.time()
    if (
        not isinstance(claims, dict)
        or any(claims.get(k) != v for k, v in expect.items())
        or not isinstance(claims.get("exp"), int)
        or not isinstance(claims.get("iat"), int)
        or claims["exp"] < now
        or claims["iat"] > now + SKEW_S
        or not isinstance(claims.get("values"), dict)
        or not isinstance(claims.get("target"), dict)
    ):
        raise ConnectError("CONNECT-SEALING")
    return claims


class ConnectClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        token: Token,
        *,
        service: str,
        allow_plaintext: bool = False,
    ) -> None:
        self.http, self.token, self.service = http, token, service
        # Credentials for a server without TLS only with the development switch.
        self.allow_plaintext = allow_plaintext

    async def _call(self, method: str, url: str, **kw: Any) -> dict[str, Any]:
        try:
            headers = {"Authorization": f"Bearer {await self.token()}"}
            r = await self.http.request(method, url, headers=headers, **kw)
        except httpx.HTTPError:
            raise ConnectError("CONNECT-UNREACHABLE") from None
        except PermissionError as exc:
            # No grant of the person where one is needed (ADR 0027).
            raise ConnectError(
                getattr(exc, "code", "ASSIST-GRANT-MISSING"), detail=getattr(exc, "detail", "")
            ) from None
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code != 200 or not isinstance(body, dict):  # noqa: PLR2004
            code = body.get("code") if isinstance(body, dict) else None
            raise ConnectError(str(code or "CONNECT-ERROR"))
        return body

    async def accounts(self, person: str, *, protocol: str | None = None) -> list[AccountInfo]:
        query = {"person": person, **({"protocol": protocol} if protocol else {})}
        body = await self._call("POST", "/api/v1/use/accounts", json=query)
        return [AccountInfo.of(a) for a in body.get("accounts", [])]

    async def login(self, person: str, account: AccountInfo) -> Login:
        private, public = _recipient_key()
        nonce = secrets.token_urlsafe(32)
        body = await self._call(
            "POST",
            "/api/v1/use",
            json={
                "person": person,
                "account": account.id,
                "public_key": public,
                "client_nonce": nonce,
            },
        )
        claims = _open(
            body.get("sealed"),
            private,
            str(body.get("reference", "")),
            {
                "account": account.id,
                "person": person,
                "service": self.service,
                "client_nonce": nonce,
            },
        )
        values, target = claims["values"], claims["target"]
        if target.get("tls") is not True and not self.allow_plaintext:
            raise ConnectError("CONNECT-PLAINTEXT")
        try:
            return Login(
                str(target["host"]),
                int(target["port"]),
                bool(target["tls"]),
                str(values.get("username", account.username)),
                str(values["password"]),
                str(target.get("path", "")),
            )
        except (KeyError, TypeError, ValueError):
            raise ConnectError("CONNECT-SEALING") from None


class ServiceToken:
    """Client-credentials token of the module's service account, reused until near its end."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        issuer: str,
        *,
        client_id: str,
        client_secret: str,
        clock: Callable[[], float] = time.monotonic,
        token_url: str = "",
    ) -> None:
        self.http, self.url = http, f"{back_channel(issuer, token_url)}/token"
        self.client_id, self._secret, self.clock = client_id, client_secret, clock
        self._token, self._until = "", 0.0

    async def __call__(self) -> str:
        if self._token and self.clock() < self._until - TOKEN_MARGIN_S:
            return self._token
        try:
            r = await self.http.post(
                self.url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": self._secret,
                },
            )
            body = r.json()
        except (httpx.HTTPError, ValueError):
            raise ConnectError("CONNECT-UNREACHABLE") from None
        if r.status_code != 200 or "access_token" not in body:  # noqa: PLR2004
            raise ConnectError("CONNECT-SERVICE-TOKEN")
        self._token = str(body["access_token"])
        self._until = self.clock() + float(body.get("expires_in", 60))
        return self._token


class PersonConnections(Protocol):
    """The registry as the person sees it, called with the person's own session (ADR 0020)."""

    async def installed(self, token: str) -> list[str]: ...

    async def approved_targets(self, token: str) -> list[dict[str, Any]]: ...

    async def my_accounts(self, token: str) -> list[dict[str, Any]]: ...

    async def add_account(self, token: str, body: dict[str, Any]) -> dict[str, Any]: ...

    async def set_services(self, token: str, account: str, services: list[str]) -> None: ...

    async def delete_account(self, token: str, account: str) -> None: ...


class HttpPersonConnections:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http

    async def _call(self, method: str, url: str, token: str, **kw: Any) -> Any:
        try:
            r = await self.http.request(
                method, url, headers={"Authorization": f"Bearer {token}"}, **kw
            )
        except httpx.HTTPError:
            raise ConnectError("CONNECT-UNREACHABLE") from None
        if r.status_code == 204:  # noqa: PLR2004
            return None
        try:
            body = r.json()
        except ValueError:
            raise ConnectError("CONNECT-ERROR") from None
        if r.status_code not in (200, 201):
            code = body.get("code") if isinstance(body, dict) else None
            raise ConnectError(str(code or "CONNECT-ERROR"))
        return body

    async def installed(self, token: str) -> list[str]:
        return list((await self._call("GET", "/api/v1/services", token))["services"])

    async def approved_targets(self, token: str) -> list[dict[str, Any]]:
        found = (await self._call("GET", "/api/v1/targets", token))["targets"]
        return [t for t in found if t.get("state") == "approved"]

    async def my_accounts(self, token: str) -> list[dict[str, Any]]:
        return list((await self._call("GET", "/api/v1/me/accounts", token))["accounts"])

    async def add_account(self, token: str, body: dict[str, Any]) -> dict[str, Any]:
        return dict(await self._call("POST", "/api/v1/me/accounts", token, json=body))

    async def set_services(self, token: str, account: str, services: list[str]) -> None:
        await self._call(
            "PATCH", f"/api/v1/me/accounts/{account}", token, json={"services": services}
        )

    async def delete_account(self, token: str, account: str) -> None:
        await self._call("DELETE", f"/api/v1/me/accounts/{account}", token)
