"""Stand-in of the identity provider for the gate: code, refresh, exchange, keys.

As the core's realm: no scope and no audience for the gate itself, so a scope other
than `openid` and `offline_access` is refused (`invalid_scope`) and the gate's own
tokens name no `aud`; a token issued to another client is not exchanged.

Only what the gate uses: the authorization code of a signed-in person (with
`offline_access`), refreshing that offline token, Standard Token Exchange V2
to one audience, revocation, and the key set. Tokens are RS256 JWTs.

The client authenticates as at the core's realm: `private_key_jwt` with the key
registered for `assist-gate` (ASS-39-A1). A client secret, HTTP Basic, an
assertion of another key or seen before is `invalid_client`. As Keycloak with a
fixed host name does, the assertion's audience must be one of the provider's
public addresses (the issuer or its token endpoint), whatever address the
request arrived at: an audience on the internal network is `invalid_client`.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any
from urllib.parse import parse_qs

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from papaia_kit.exchange import PrivateKeyJwt

from app.auth.client_key import KeyFileSigner

ISSUER = "http://kc.test/realms/papaia"
TOKEN_URL = f"{ISSUER}/protocol/openid-connect/token"
EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
# The scopes the core gives `assist-gate` for its own sign-in and refresh.
OWN_SCOPES = {"openid", "offline_access"}
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"


def client_auth() -> PrivateKeyJwt:
    """A client authentication with a fresh EC P-256 key of its own."""
    return PrivateKeyJwt(KeyFileSigner(ec.generate_private_key(ec.SECP256R1())))


# The gate's client and the key the stand-in has registered for it.
GATE_KEY = KeyFileSigner(ec.generate_private_key(ec.SECP256R1()))
GATE = ("assist-gate", PrivateKeyJwt(GATE_KEY))


class StandInKeycloak:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.codes: dict[str, str] = {}  # code -> person
        self.offline: dict[str, str] = {}  # offline token -> person
        self.exchanges = 0
        self.extra_audience: str | None = None  # misbehaving exchange
        self.lifetime = 300
        # CIBA: auth_req_id -> [person, message, state]; notifications sent
        self.ciba: dict[str, list[str]] = {}
        self.notified: list[dict[str, str]] = []
        self.answers: list[tuple[str, dict[str, Any]]] = []
        # `person_id` of a person in exchanged tokens (CORE-P01), when known.
        self.person_ids: dict[str, str] = {}
        # Realm roles of a person, put into every token exchanged for her now.
        self.roles: dict[str, list[str]] = {}
        # Registered public keys per client (the realm sync's `client_keys`).
        self.client_keys: dict[str, list[dict[str, str]]] = {GATE[0]: GATE_KEY.jwks()["keys"]}
        self.seen_jti: set[str] = set()

    def code_for(self, person: str) -> str:
        code = uuid.uuid4().hex
        self.codes[code] = person
        return code

    def _jwt(self, **claims: Any) -> str:
        now = int(time.time())
        # Every token is a new one, as the provider issues them: its own `jti`.
        body = {"iss": ISSUER, "iat": now, "exp": now + self.lifetime, "jti": uuid.uuid4().hex}
        body |= claims
        return jwt.encode(body, self.key, algorithm="RS256", headers={"kid": "k1"})

    def authenticated(self, request: httpx.Request, form: dict[str, str]) -> str | None:
        """The client of a valid, fresh `private_key_jwt` assertion, else None."""
        if "authorization" in request.headers or "client_secret" in form:
            return None
        if form.get("client_assertion_type") != ASSERTION_TYPE:
            return None
        raw = form.get("client_assertion", "")
        client = form.get("client_id", "")
        keys = {k["kid"]: k for k in self.client_keys.get(client, [])}
        try:
            public = keys[str(jwt.get_unverified_header(raw).get("kid"))]
            claims = jwt.decode(
                raw,
                jwt.PyJWK(public).key,
                algorithms=[public["alg"]],
                # The provider's public addresses, never the one the request went to.
                audience=[ISSUER, TOKEN_URL],
                issuer=client,
                options={"require": ["exp", "iat", "jti", "sub"]},
            )
        except (KeyError, jwt.PyJWTError):
            return None
        if claims["sub"] != client or claims["exp"] - claims["iat"] > 60:  # noqa: PLR2004
            return None
        if claims["jti"] in self.seen_jti:
            return None
        self.seen_jti.add(claims["jti"])
        return client

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/certs"):
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            return httpx.Response(200, json={"keys": [{**jwk, "kid": "k1", "alg": "RS256"}]})
        auth = request.headers.get("authorization", "")
        if path.endswith("/ext/ciba/auth/callback"):
            # Assist answers with the token of the notification.
            known = {n["token"] for n in self.notified}
            if auth.removeprefix("Bearer ") not in known:
                return httpx.Response(401)
            self.answers.append((auth.removeprefix("Bearer "), json.loads(request.content)))
            return httpx.Response(200)
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if self.authenticated(request, form) != GATE[0]:
            return httpx.Response(401, json={"error": "invalid_client"})
        if path.endswith("/ext/ciba/auth"):
            if not set(form.get("scope", "").split()) <= OWN_SCOPES:
                return httpx.Response(400, json={"error": "invalid_scope"})
            rid = uuid.uuid4().hex
            self.ciba[rid] = [form["login_hint"], form.get("binding_message", ""), "pending"]
            channel = self._jwt(sub=f"sub-{form['login_hint']}", aud=ISSUER, azp="assist-gate")
            self.notified.append({"token": channel, "message": form.get("binding_message", "")})
            return httpx.Response(200, json={"auth_req_id": rid, "expires_in": 120, "interval": 0})
        if path.endswith("/revoke"):
            self.offline.pop(form.get("token", ""), None)
            return httpx.Response(200)
        grant = form.get("grant_type")
        if grant != EXCHANGE and not set(form.get("scope", "").split()) <= OWN_SCOPES:
            return httpx.Response(400, json={"error": "invalid_scope"})
        if grant == "authorization_code":
            person = self.codes.pop(form.get("code", ""), None)
            if person is None or "code_verifier" not in form:
                return httpx.Response(400, json={"error": "invalid_grant"})
            offline = f"off-{uuid.uuid4().hex}"
            self.offline[offline] = person
            access = self._jwt(sub=person, azp="assist-gate")
            return httpx.Response(200, json={"access_token": access, "refresh_token": offline})
        if grant == "refresh_token":
            person = self.offline.get(form.get("refresh_token", ""))
            if person is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            access = self._jwt(sub=person, azp="assist-gate")
            return httpx.Response(200, json={"access_token": access})
        if grant == EXCHANGE:
            self.exchanges += 1
            subject = jwt.decode(form["subject_token"], options={"verify_signature": False})
            if subject.get("azp") != GATE[0]:
                return httpx.Response(403, json={"error": "access_denied"})
            aud: Any = form["audience"]
            if self.extra_audience:
                aud = [aud, self.extra_audience]
            pid = self.person_ids.get(subject["sub"])
            extra: dict[str, Any] = {"person_id": pid} if pid else {}
            if subject["sub"] in self.roles:
                extra["realm_access"] = {"roles": list(self.roles[subject["sub"]])}
            # Answer as the provider does (RFC 8693 section 2.2.1).
            return httpx.Response(
                200,
                json={
                    "access_token": self._jwt(
                        sub=subject["sub"], aud=aud, azp="assist-gate", **extra
                    ),
                    "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
                    "token_type": "Bearer",
                    "expires_in": self.lifetime,
                },
            )
        if grant == "urn:openid:params:grant-type:ciba":
            entry = self.ciba.get(form.get("auth_req_id", ""))
            if entry is None or entry[2] == "denied":
                return httpx.Response(400, json={"error": "access_denied"})
            if entry[2] == "pending":
                return httpx.Response(400, json={"error": "authorization_pending"})
            person = f"sub-{entry[0]}"
            offline = f"off-{uuid.uuid4().hex}"
            self.offline[offline] = person
            access = self._jwt(sub=person, azp="assist-gate")
            return httpx.Response(200, json={"access_token": access, "refresh_token": offline})
        return httpx.Response(400, json={"error": "unsupported_grant_type"})

    def decide(self, login_hint: str, allow: bool) -> None:
        for entry in self.ciba.values():
            if entry[0] == login_hint and entry[2] == "pending":
                entry[2] = "approved" if allow else "denied"

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
