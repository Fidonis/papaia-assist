"""Identity helpers of the local development stack only (ADR 0004; never in the image).

The development realm (`make dev-up`, docker/dev/keycloak/setup_realm.py) registers the
public keys of `assist-gate` and `assist-web` from `docker/dev/keys/<client>/`; this
module signs their assertions with the private keys there (`private_key_jwt`, as in
an installation). `grant_for_dev_user` stands in for the browser's code flow with the
password grant of a synthetic person; the product package has no such path.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import jwt
from papaia_kit.exchange import ExchangeClient, ExchangeError, PrivateKeyJwt

from app.auth.client_key import KEY_FILE, assertion, client_auth, create_client_key
from app.auth.registry_grant import GRANT_SCOPE, REFRESH_SCOPE
from app.auth.step_token import check_step_token

ROOT = Path(__file__).resolve().parents[1]
DEV_VALUES = ROOT / "docker" / "dev" / "dev-values.conf"
DEV_KEYS = ROOT / "docker" / "dev" / "keys"
DEV_ISSUER = "http://localhost:56080/realms/papaia"
DEV_CLIENTS = ("assist-gate", "assist-web")


def dev_values() -> dict[str, str]:
    return dict(
        line.split("=", 1)
        for line in DEV_VALUES.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#") and "=" in line
    )


def dev_key_folder(client: str) -> Path:
    """The key folder of a development client; the key pair is made on first use."""
    if client not in DEV_CLIENTS:
        raise ValueError(f"{client!r} has no development key")
    folder = DEV_KEYS / client
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    create_client_key(folder)
    return folder


def dev_key_file(client: str) -> Path:
    return dev_key_folder(client) / KEY_FILE


def dev_auth(client: str) -> PrivateKeyJwt:
    return client_auth(dev_key_file(client))


class GrantError(RuntimeError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class StandingGrant:
    person: str  # Keycloak subject
    offline_token: str = field(repr=False)  # good for one use: each renewal puts in the next


@dataclass(frozen=True)
class StepToken:
    audience: str
    expires_at: float
    raw: str = field(repr=False)


class KeycloakExchange:
    """The gate's grant and step tokens at the development Keycloak (measurements, live tests)."""

    def __init__(
        self,
        issuer: str,
        client_id: str,
        auth: PrivateKeyJwt,
        *,
        http: httpx.Client | None = None,
    ) -> None:
        self.issuer = issuer.rstrip("/")
        self.client_id, self._auth = client_id, auth
        self.http = http or httpx.Client(timeout=10)
        self._jwks = jwt.PyJWKClient(f"{self.issuer}/protocol/openid-connect/certs")
        self._kit = ExchangeClient(token_endpoint=self.token_url, client_id=client_id, auth=auth)

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> KeycloakExchange:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def token_url(self) -> str:
        return f"{self.issuer}/protocol/openid-connect/token"

    @classmethod
    def from_dev_values(cls, base: str = "http://localhost:56080") -> KeycloakExchange:
        return cls(f"{base}/realms/papaia", "assist-gate", dev_auth("assist-gate"))

    def _client(self) -> dict[str, str]:
        return assertion(self._auth, self.client_id, self.token_url, time.time())

    def _checked(self, raw: str, audience: str | None = None) -> dict[str, object]:
        key = self._jwks.get_signing_key_from_jwt(raw)
        return dict(
            jwt.decode(
                raw,
                key.key,
                algorithms=["RS256", "ES256"],
                issuer=self.issuer,
                audience=audience,
                options={"verify_aud": audience is not None},
            )
        )

    def grant_for_dev_user(self, username: str) -> StandingGrant:
        """Stands for the code flow of a signed-in session: the password of a synthetic person."""
        r = self.http.post(
            self.token_url,
            data={
                "grant_type": "password",
                "username": username,
                "password": dev_values()["ASSIST_DEV_USER_PASSWORD"],
                "scope": GRANT_SCOPE,
                **self._client(),
            },
        )
        r.raise_for_status()
        body = r.json()
        sub = self._checked(body["access_token"])["sub"]
        return StandingGrant(person=str(sub), offline_token=body["refresh_token"])

    def step_token(self, grant: StandingGrant, target: str) -> StepToken:
        r = self.http.post(
            self.token_url,
            data={
                "grant_type": "refresh_token",
                "refresh_token": grant.offline_token,
                "scope": REFRESH_SCOPE,
                **self._client(),
            },
        )
        if r.status_code != httpx.codes.OK:
            raise GrantError("standing grant is missing or revoked", "ASSIST-GRANT-MISSING")
        subject, grant.offline_token = r.json()["access_token"], r.json()["refresh_token"]
        try:
            # The kit builds the one exchange pattern: one audience per token.
            raw = self._kit.exchange(subject, target).access_token
        except ExchangeError:
            raise GrantError("token exchange refused", "ASSIST-GRANT-EXCHANGE") from None
        claims = self._checked(raw, audience=target)
        check_step_token(
            claims,
            issuer=self.issuer,
            target=target,
            person=grant.person,
            gate_client=self.client_id,
            now=time.time(),
        )
        exp = claims["exp"]
        assert isinstance(exp, int | float)  # noqa: S101 - checked by jwt.decode
        return StepToken(audience=target, expires_at=float(exp), raw=raw)

    def claims(self, raw: str, audience: str | None = None) -> dict[str, object]:
        """The claims of a token of the development realm, its signature checked."""
        return self._checked(raw, audience)

    def password_token(self, client: str, username: str, scope: str = "openid") -> str:
        """An access token of a synthetic person for `client` (password grant, dev only)."""
        r = self.http.post(
            self.token_url,
            data={
                "grant_type": "password",
                "username": username,
                "password": dev_values()["ASSIST_DEV_USER_PASSWORD"],
                "scope": scope,
                **assertion(dev_auth(client), client, self.token_url, time.time()),
            },
        )
        r.raise_for_status()
        return str(r.json()["access_token"])
