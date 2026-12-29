"""The connection registry with the person's own token (SE-02, SE-03, SE-04; ADR 0027).

The person grants an offline session to `assist-gate` once, in a signed-in
session of their own (authorization code with PKCE). The gate keeps it sealed
in assist-db. For each use it refreshes that grant and exchanges it for a
token whose only audience is the registry; the registry then sees the person
in the token and does not have to trust the service for who it acts for.

The input channels (web chat, mail, messengers) never see a token: they name
the linked person, and the gate holds the grant. A revoked grant, an ended
session at the identity provider or a new grant ends every further token.
"""

from __future__ import annotations

import asyncio
import inspect
import secrets
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import jwt
from papaia_kit.errors import ErrorClass
from papaia_kit.exchange import ExchangeClient, ExchangeError, PrivateKeyJwt
from papaia_kit.names import InvalidName, exchange_scope

from app.auth.client_key import assertion
from app.auth.sealed import SealedRow, SealedStore, SealError
from app.auth.step_token import StepTokenError, check_step_token
from app.auth.transit import TransitSealer

REGISTRY = "papaia-connect"
ALGORITHMS = ["RS256", "ES256", "PS256"]
# What a grant asks for at the sign-in: an offline session of assist-gate and nothing else.
# The gate is no audience: the core's realm has no scope `aud-assist-gate` and refuses one.
# Keycloak exchanges a token for the client it was issued to, whether or not `aud` names it.
GRANT_SCOPE = "openid offline_access"
# The token of a refresh is only the subject of the exchange, so it carries no more than this.
REFRESH_SCOPE = "openid"
# A cached token is not handed out in its last seconds.
MARGIN_S = 30.0


async def _maybe(value: Any) -> Any:
    """The key file seals in place; Transit seals over the network."""
    return await value if inspect.isawaitable(value) else value


class GrantMissingError(PermissionError):
    def __init__(
        self, message: str, code: str = "ASSIST-GRANT-MISSING", *, detail: str = ""
    ) -> None:
        super().__init__(message)
        # detail: the code shown with an approval request, for the person only
        self.code, self.detail = code, detail


class GrantStore(Protocol):
    async def put(
        self,
        person: str,
        target: str,
        grant_id: str,
        row: SealedRow,
        expires: float | None = None,
    ) -> str | None:
        """Store the grant (ending at `expires`, epoch seconds); returns the id it replaced."""
        ...

    async def get(self, person: str, target: str) -> tuple[str, SealedRow] | None:
        """The person's grant for the target unless revoked or ended."""
        ...

    async def delete(self, person: str, target: str) -> str | None:
        """Remove the grant; returns its id, if there was one."""
        ...


@dataclass
class MemoryGrantStore:
    rows: dict[tuple[str, str], tuple[str, SealedRow]] = field(default_factory=dict)
    revoked: set[str] = field(default_factory=set)
    events: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    clock: Callable[[], float] = time.time
    ends: dict[str, float] = field(default_factory=dict)

    async def put(
        self,
        person: str,
        target: str,
        grant_id: str,
        row: SealedRow,
        expires: float | None = None,
    ) -> str | None:
        old = self.rows.get((person, target))
        self.rows[(person, target)] = (grant_id, row)
        if expires is not None:
            self.ends[grant_id] = expires
        self.events.append(("grant.created", person, {"grant": grant_id, "target": target}))
        return None if old is None else old[0]

    async def get(self, person: str, target: str) -> tuple[str, SealedRow] | None:
        entry = self.rows.get((person, target))
        if entry is None or entry[0] in self.revoked:
            return None
        end = self.ends.get(entry[0])
        return None if end is not None and end <= self.clock() else entry

    def revoke(self, person: str, target: str) -> None:
        self.revoked.add(self.rows[(person, target)][0])

    async def delete(self, person: str, target: str) -> str | None:
        old = self.rows.pop((person, target), None)
        if old is None:
            return None
        self.events.append(("grant.revoked", person, {"grant": old[0], "target": target}))
        return old[0]


class _LoopTransport:
    """The kit's token transport over the gate's own HTTP client.

    The kit's exchange client is synchronous; the gate runs it in a worker
    thread and its one request goes back to the event loop of the gate, so the
    same client, TLS settings and timeouts carry every call to the provider.

    The kit takes the address it posts to as the audience of its client
    assertion. The gate names the issuer there, which Keycloak accepts as that
    audience, and this transport carries the request to the token endpoint
    (`routes`: the issuer to the token endpoint on the internal network); any
    other address is refused.
    """

    MAX_RESPONSE = 64 * 1024

    def __init__(self, http: httpx.AsyncClient, routes: Mapping[str, str]) -> None:
        self.http = http
        self.routes = dict(routes)
        self.loop: asyncio.AbstractEventLoop | None = None

    def post_form(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        if self.loop is None:
            raise OSError("no event loop")
        target = self.routes.get(url)
        if target is None:
            raise OSError("no route to the identity provider for this address")
        call = self.http.post(target, data=dict(form), headers=dict(headers), timeout=timeout)
        try:
            r = asyncio.run_coroutine_threadsafe(call, self.loop).result(timeout + 1)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise OSError("identity provider unreachable") from exc
        if len(r.content) > self.MAX_RESPONSE:
            raise OSError("response too large")
        return r.status_code, r.content


def _own_scope(audience: str) -> str | None:
    """The exchange scope of an audience as the kit builds it; None for a bad name."""
    try:
        return exchange_scope(audience)
    except InvalidName:
        return None


# Refusals of the kit by what they mean for the person's grant.
_ENDED = {ErrorClass.IDENTITY_REVOKED, ErrorClass.UNAUTHENTICATED}
_TOKEN_CODES = {
    "audience_not_single": "ASSIST-TOKEN-AUDIENCE",
    "azp_mismatch": "ASSIST-TOKEN-PARTY",
    "sub_not_preserved": "ASSIST-TOKEN-SUBJECT",
}


class GateExchange:
    """The identity provider as the gate uses it: code, refresh, exchange, keys.

    Every exchange goes through `papaia_kit.exchange`: exactly one audience
    and the scope `aud-<audience>` per request, the issued token checked
    before use (PLT-11, architecture V-13). The gate authenticates every
    request with `private_key_jwt` (ASS-39-A1): a fresh assertion signed with
    its own key, audience the issuer, also when it posts to the token endpoint
    on the internal network; it holds no secret.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        issuer: str,
        client_id: str,
        auth: PrivateKeyJwt,
        *,
        clock: Callable[[], float] = time.time,
        token_url: str = "",
        jwks_url: str = "",
    ) -> None:
        if not isinstance(auth, PrivateKeyJwt):
            raise TypeError("the gate authenticates with private_key_jwt only")
        self.http, self.issuer = http, issuer.rstrip("/")
        self.client_id, self._auth = client_id, auth
        self.clock = clock
        self._keys: dict[str, Any] = {}
        # Endpoints on the internal network; empty: the issuer's.
        self._token_url = token_url or f"{self._endpoint}/token"
        self._jwks_url = jwks_url or f"{self._endpoint}/certs"
        # The kit names the issuer as the assertion's audience; the transport posts
        # to the token endpoint.
        self._transport = _LoopTransport(http, {self.issuer: self._token_url})
        self._kit = ExchangeClient(
            token_endpoint=self.issuer,
            client_id=client_id,
            auth=auth,
            transport=self._transport,
            clock=clock,
        )

    @property
    def _endpoint(self) -> str:
        return f"{self.issuer}/protocol/openid-connect"

    async def _post(self, path: str, data: dict[str, str]) -> httpx.Response:
        # One assertion per request, its audience the issuer at every endpoint of the
        # client (CIBA, revocation too): Keycloak checks it against its own public
        # addresses, not against the address the request goes to.
        client = assertion(self._auth, self.client_id, self.issuer, self.clock())
        try:
            url = self._token_url if path == "token" else f"{self._endpoint}/{path}"
            return await self.http.post(url, data={**data, **client})
        except httpx.HTTPError:
            raise GrantMissingError("identity provider unreachable", "ASSIST-GRANT-IDP") from None

    async def _key(self, kid: str) -> Any:
        if kid not in self._keys:
            r = await self.http.get(self._jwks_url)
            r.raise_for_status()
            # Signing keys only: the set also lists encryption keys (`use: enc`).
            self._keys = {
                k["kid"]: jwt.PyJWK(k).key
                for k in r.json()["keys"]
                if "kid" in k and k.get("use", "sig") == "sig"
            }
        if kid not in self._keys:
            raise GrantMissingError("unknown signing key", "ASSIST-GRANT-IDP")
        return self._keys[kid]

    async def redeem(self, code: str, verifier: str, redirect_uri: str) -> tuple[str, str]:
        """(person, offline token) of an authorization code given to the gate."""
        claims, offline = await self.redeem_claims(code, verifier, redirect_uri)
        return str(claims["sub"]), offline

    async def redeem_claims(
        self, code: str, verifier: str, redirect_uri: str
    ) -> tuple[dict[str, Any], str]:
        """(checked claims of the access token, offline token) of a code given to the gate.

        The claims carry `auth_time`, so a delegation can require a fresh sign-in.
        """
        r = await self._post(
            "token",
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
            },
        )
        body = r.json() if r.status_code == httpx.codes.OK else {}
        offline, access = body.get("refresh_token"), body.get("access_token")
        if not offline or not access:
            raise GrantMissingError("the code was not accepted", "ASSIST-GRANT-CODE")
        return await self._verified(access, audience=None), str(offline)

    async def _verified(self, raw: str, *, audience: str | None) -> dict[str, Any]:
        try:
            key = await self._key(str(jwt.get_unverified_header(raw).get("kid", "")))
            return dict(
                jwt.decode(
                    raw,
                    key,
                    algorithms=ALGORITHMS,
                    issuer=self.issuer,
                    audience=audience,
                    options={"verify_aud": audience is not None},
                )
            )
        except jwt.PyJWTError:
            raise GrantMissingError(
                "token not issued by the provider", "ASSIST-GRANT-IDP"
            ) from None

    async def step(
        self, offline: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, float]:
        """A token for exactly `target`, for the grant's person; (token, expiry)."""
        raw, claims = await self.checked_step(offline, person, target, scope)
        return raw, float(claims["exp"])

    async def checked_step(
        self, offline: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, dict[str, Any]]:
        """As `step`, with the claims of the token as checked against the provider's keys."""
        if scope and scope != _own_scope(target):
            # The kit asks for `aud-<audience>` alone; nothing else is requested.
            raise GrantMissingError("only the audience's own scope", "ASSIST-GRANT-EXCHANGE")
        r = await self._post(
            "token",
            {"grant_type": "refresh_token", "refresh_token": offline, "scope": REFRESH_SCOPE},
        )
        if r.status_code != httpx.codes.OK:
            raise GrantMissingError("standing grant is missing or ended")
        subject = str(r.json()["access_token"])
        own = await self._verified(subject, audience=None)
        # Issued to the gate itself, for the person the grant belongs to: this is what
        # makes it the gate's own token, as it names no audience.
        if own.get("azp") != self.client_id:
            raise StepTokenError("token was not issued to the gate", "ASSIST-TOKEN-PARTY")
        if own.get("sub") != person:
            raise StepTokenError("token is not for the grant's person", "ASSIST-TOKEN-SUBJECT")
        raw = await self._exchange(subject, target)
        claims = await self._verified(raw, audience=None)
        check_step_token(
            claims,
            issuer=self.issuer,
            target=target,
            person=person,
            gate_client=self.client_id,
            now=self.clock(),
        )
        return raw, claims

    async def _exchange(self, subject: str, target: str) -> str:
        """One exchange through the kit; its refusals become the gate's codes."""
        self._transport.loop = asyncio.get_running_loop()
        try:
            token = await asyncio.to_thread(self._kit.exchange, subject, target)
        except ExchangeError as exc:
            if exc.error_class in _ENDED:
                raise GrantMissingError("standing grant is missing or ended") from None
            if exc.error_class is ErrorClass.UPSTREAM_UNAVAILABLE:
                raise GrantMissingError(
                    "identity provider unreachable", "ASSIST-GRANT-IDP"
                ) from None
            if exc.reason in _TOKEN_CODES:
                code = _TOKEN_CODES[exc.reason]
                raise StepTokenError("exchanged token breaks the rules", code) from None
            raise GrantMissingError("token exchange refused", "ASSIST-GRANT-EXCHANGE") from None
        return token.access_token

    async def ciba_start(self, login_hint: str, message: str) -> tuple[str, float, float]:
        """Ask the person for a tap (CIBA); (request id, poll interval, lifetime)."""
        r = await self._post(
            "ext/ciba/auth",
            {
                "scope": GRANT_SCOPE,
                "login_hint": login_hint,
                "binding_message": message,
            },
        )
        if r.status_code != httpx.codes.OK:
            raise GrantMissingError("the approval was not requested", "ASSIST-GRANT-APPROVAL")
        body = r.json()
        return (
            str(body["auth_req_id"]),
            float(body.get("interval", 2)),
            float(body.get("expires_in", 120)),
        )

    async def ciba_poll(self, request_id: str) -> tuple[str, str, str]:
        """("pending" | "slow" | "denied" | "ok", person, offline token)."""
        r = await self._post(
            "token", {"grant_type": "urn:openid:params:grant-type:ciba", "auth_req_id": request_id}
        )
        if r.status_code == httpx.codes.OK:
            body = r.json()
            claims = await self._verified(str(body["access_token"]), audience=None)
            return "ok", str(claims["sub"]), str(body["refresh_token"])
        error = r.json().get("error", "") if r.content else ""
        if error == "authorization_pending":
            return "pending", "", ""
        if error == "slow_down":
            return "slow", "", ""
        return "denied", "", ""

    async def end(self, offline: str) -> None:
        """End an offline session at the provider; a failure leaves it to run out."""
        try:
            await self._post("revoke", {"token": offline, "token_type_hint": "refresh_token"})
        except GrantMissingError:
            return


class RegistryGrants:
    """The gate's side: grants for the registry and tokens from them."""

    def __init__(
        self,
        store: GrantStore,
        sealed: SealedStore | TransitSealer,
        exchange: GateExchange,
        *,
        target: str = REGISTRY,
        clock: Callable[[], float] = time.time,
        window_s: float | None = None,
    ) -> None:
        self.store, self.sealed, self.exchange = store, sealed, exchange
        self.target, self.clock = target, clock
        # With a window every grant ends by itself after it (profile kritis);
        # None: a standing grant that lasts while the provider keeps the session.
        self.window_s = window_s
        # (person, audience) -> (token, expiry, its checked claims)
        self._cache: dict[tuple[str, str], tuple[str, float, dict[str, Any]]] = {}
        # Further audiences the same grant may be exchanged for: audience -> scope.
        self._audiences: dict[str, str] = {}
        # person -> (code shown, request id, monotonic end of the request)
        self._asking: dict[str, tuple[str, str, float]] = {}

    async def grant(self, person: str, code: str, verifier: str, redirect_uri: str) -> None:
        """Keep the grant of a code, only if the code belongs to `person`."""
        subject, offline = await self.exchange.redeem(code, verifier, redirect_uri)
        if subject != person:
            await self.exchange.end(offline)
            raise GrantMissingError("the code is another person's", "ASSIST-GRANT-PERSON")
        await self.keep(person, offline)

    async def keep(self, person: str, offline: str) -> None:
        """Seal and store an offline token the provider issued for `person`.

        Called after the provider confirmed the person (code flow above); the
        development harness calls it with a token of a password sign-in.
        """
        old = await self._offline(person)
        gid = uuid.uuid4().hex
        row = await _maybe(
            self.sealed.seal(
                grant_id=gid, person=person, target=self.target, secret=offline.encode()
            )
        )
        expires = None if self.window_s is None else self.clock() + self.window_s
        await self.store.put(person, self.target, gid, row, expires)
        self.forget(person)
        if old is not None:
            await self.exchange.end(old)

    async def ask(self, person: str, login_hint: str) -> str:
        """Ask the person for a tap; returns the code shown with the request.

        One open request per person. Nothing waits in the background: after
        the person's answer assist-api asks the gate to `collect` it, and the
        next use of the registry tries the same (FA-61, ADR 0027).
        """
        open_ = self._asking.get(person)
        if open_ is not None and open_[2] > time.monotonic():
            return open_[0]
        code = f"{secrets.randbelow(10000):04d}"
        rid, _, lifetime = await self.exchange.ciba_start(login_hint, f"Assist-{code}")
        self._asking[person] = (code, rid, time.monotonic() + lifetime)
        return code

    async def collect(self, person: str) -> bool:
        """Fetch the answered request of the person once; True if a grant was kept.

        An approval by another person than the one asked is ended at once.
        """
        open_ = self._asking.get(person)
        if open_ is None:
            return False
        if open_[2] <= time.monotonic():
            del self._asking[person]
            return False
        state, subject, offline = await self.exchange.ciba_poll(open_[1])
        if state in ("pending", "slow"):
            return False
        del self._asking[person]
        if state != "ok":
            return False
        if subject != person:
            await self.exchange.end(offline)
            return False
        await self.keep(person, offline)
        return True

    async def _offline(self, person: str) -> str | None:
        entry = await self.store.get(person, self.target)
        if entry is None:
            return None
        gid, row = entry
        try:
            opened = self.sealed.open(row, grant_id=gid, person=person, target=self.target)
            return bytes(await _maybe(opened)).decode()
        except SealError:
            return None

    async def revoke(self, person: str) -> None:
        """The person ends the grant: the sealed row goes, and the session too."""
        offline = await self._offline(person)
        await self.store.delete(person, self.target)
        self.forget(person)
        if offline is not None:
            await self.exchange.end(offline)

    async def granted(self, person: str) -> bool:
        return await self.store.get(person, self.target) is not None

    def forget(self, person: str) -> None:
        for key in [k for k in self._cache if k[0] == person]:
            del self._cache[key]

    def allow(self, audience: str, scope: str) -> None:
        """Another service the person's grant may be used for (ADR 0029).

        Its scope is `aud-<audience>`, the one scope the kit requests.
        """
        if scope and scope != _own_scope(audience):
            raise ValueError(f"the scope of {audience!r} must be its own exchange scope")
        self._audiences[audience] = scope

    async def token(self, person: str, audience: str = "") -> str:
        """A token of the person for the registry, or for an allowed audience."""
        aud = audience or self.target
        if aud != self.target and aud not in self._audiences:
            raise GrantMissingError("the grant is not for this service", "ASSIST-GRANT-EXCHANGE")
        cached = self._cache.get((person, aud))
        # A revocation still counts: the grant must exist for every use.
        fresh = cached is not None and cached[1] - MARGIN_S > self.clock()
        if cached is not None and fresh and await self.store.get(person, self.target):
            return cached[0]
        self.forget(person)
        offline = await self._offline(person)
        if offline is None and await self.collect(person):
            offline = await self._offline(person)
        if offline is None:
            raise GrantMissingError("no grant for the registry")
        raw, claims = await self.exchange.checked_step(
            offline, person, aud, self._audiences.get(aud, "")
        )
        self._cache[(person, aud)] = (raw, float(claims["exp"]), claims)
        return raw

    def claims(self, token: str) -> dict[str, Any]:
        """The checked claims of a token this gate holds for a person (never read unchecked).

        Only a token `token()` handed out and still keeps has claims here; any other
        is refused, so nothing is ever taken from a token whose signature was not checked.
        """
        for raw, _, claims in self._cache.values():
            if raw == token:
                return dict(claims)
        raise GrantMissingError("the token is not one the gate holds", "ASSIST-GRANT-EXCHANGE")
