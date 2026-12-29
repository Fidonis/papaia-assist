"""The connection registry with the person's own token (SE-02, SE-03, SE-04; ADR 0027).

The person grants an offline session to `assist-gate` once, in a signed-in
session of their own (authorization code with PKCE). The gate keeps it sealed
in assist-db. For each use it renews that grant (`renewal`: the next token is
stored before this one's access token is used) and exchanges it for a token
whose only audience is the registry; the registry then sees the person in the
token and does not have to trust the service for who it acts for.

The input channels (web chat, mail, messengers) never see a token: they name
the linked person, and the gate holds the grant. A revoked grant, an ended
session at the identity provider or a new grant ends every further token.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import jwt
from papaia_kit.errors import ErrorClass
from papaia_kit.exchange import ExchangeClient, ExchangeError, PrivateKeyJwt
from papaia_kit.names import InvalidName, exchange_scope

from app.auth.client_key import assertion
from app.auth.endpoints import back_channel
from app.auth.renewal import (
    PROVIDER_S,
    REGISTRY_GRANT,
    GrantEndedError,
    GrantSessions,
    Held,
    HeldRows,
    Locks,
    Renewed,
    uninterrupted,
)
from app.auth.renewal import GrantMissingError as GrantMissingError  # noqa: PLC0414 - callers take it from here
from app.auth.sealed import SealedRow, SealedStore
from app.auth.step_token import StepTokenError, check_step_token
from app.auth.transit import TransitSealer

log = logging.getLogger(__name__)

REGISTRY = "papaia-connect"
ALGORITHMS = ["RS256", "ES256", "PS256"]
# What a grant asks for at the sign-in: an offline session of assist-gate and nothing else.
# The gate is no audience: the core's realm has no scope `aud-assist-gate` and refuses one.
# Keycloak exchanges a token for the client it was issued to, whether or not `aud` names it.
GRANT_SCOPE = "openid offline_access"
# The token of a refresh is only the subject of the exchange, so it carries no more than this.
REFRESH_SCOPE = "openid"
TOOLS = "assist.tools"  # the purpose of a delegation for tools, workflows and people
# Answers to a revocation that leave nothing to ask again: ended, or no such endpoint.
ENDED = {httpx.codes.OK, httpx.codes.NOT_FOUND, httpx.codes.METHOD_NOT_ALLOWED}
UNKNOWN_TOKEN = {"invalid_token", "invalid_grant"}
# A cached token is not handed out in its last seconds.
MARGIN_S = 30.0


class GrantRows(HeldRows, Protocol):
    """The person's grants under her lock."""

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


class Delegated(Protocol):
    """The person's delegations (`GateDelegations`)."""

    async def serves(
        self, person: str, delegation_id: str, purpose: str, max_age: float | None = None
    ) -> bool: ...

    async def redeem(
        self, person: str, purpose: str, max_age: float | None = None
    ) -> tuple[str, str] | None: ...

    def lost(self, held: Held) -> None: ...


class GrantStore(Protocol):
    async def get(self, person: str, target: str) -> tuple[str, SealedRow] | None:
        """As under the lock, to look only."""
        ...

    async def ever(self, person: str, target: str) -> bool:
        """Whether the person ever gave this grant, whatever became of it."""
        ...

    def locked(
        self, person: str, *, renewal: bool = False
    ) -> AbstractAsyncContextManager[GrantRows]:
        """The person's rows; whoever else wants them, in any process, waits.

        `renewal`: the provider is asked under the lock.
        """
        ...


@dataclass
class MemoryGrantStore:
    rows: dict[tuple[str, str], tuple[str, SealedRow]] = field(default_factory=dict)
    revoked: set[str] = field(default_factory=set)
    events: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    clock: Callable[[], float] = time.time
    ends: dict[str, float] = field(default_factory=dict)
    ended: set[tuple[str, str]] = field(default_factory=set)
    beside: Any = None  # the delegations of the same gate (`share`)
    locks: Locks = field(default_factory=Locks)

    @asynccontextmanager
    async def locked(
        self, person: str, *, renewal: bool = False
    ) -> AsyncIterator[MemoryGrantStore]:
        del renewal
        async with self.locks.held(person):
            yield self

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

    def share(self, delegations: Any) -> MemoryGrantStore:
        """The delegations of the same gate: one lock per person, sessions in common."""
        self.beside, delegations.beside, delegations.locks = delegations, self, self.locks
        return self

    def own(self, person: str) -> list[Held]:
        out = []
        for (who, target), (gid, row) in self.rows.items():
            if who == person:
                end = self.ends.get(gid)
                running = gid not in self.revoked and (end is None or end > self.clock())
                out.append(Held(REGISTRY_GRANT, gid, who, target, row, running))
        return out

    async def standing(self, person: str) -> list[Held]:
        return self.own(person) + (self.beside.own(person) if self.beside else [])

    async def drop(self, held: Held, *, lost: bool) -> None:
        if held.table != REGISTRY_GRANT:
            await self.beside.drop(held, lost=lost)
        elif self.rows.pop((held.person, held.binding), None) is not None:
            self.ended.add((held.person, held.binding))
            kind = "grant.lost" if lost else "grant.revoked"
            detail = {"grant": held.id, "target": held.binding}
            self.events.append((kind, held.person, detail))

    async def ever(self, person: str, target: str) -> bool:
        return (person, target) in self.ended or (person, target) in self.rows

    async def renewed(self, grant_id: str, row: SealedRow) -> bool:
        key = next((k for k, v in self.rows.items() if v[0] == grant_id), None)
        if key is not None:
            self.rows[key] = (grant_id, row)
        return key is not None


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
        self._endpoint = back_channel(self.issuer, token_url)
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

    async def _post(self, path: str, data: dict[str, str]) -> httpx.Response:
        # One assertion per request, its audience the issuer at every endpoint of the
        # client (CIBA, revocation too): Keycloak checks it against its own public
        # addresses, not against the address the request goes to.
        client = assertion(self._auth, self.client_id, self.issuer, self.clock())
        try:
            url = self._token_url if path == "token" else f"{self._endpoint}/{path}"
            return await self.http.post(url, data={**data, **client})
        except (httpx.HTTPError, httpx.InvalidURL):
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

    async def renew(self, offline: str) -> Renewed:
        """The gate's access token from an offline token, and the token that follows it.

        Only `invalid_grant` says something of the grant itself: `GrantEndedError`.
        Whatever else the provider answers, or no answer at all, is
        `ASSIST-GRANT-IDP`. The caller stores the new token first (`renewal`).
        """
        r = await self._post(
            "token",
            {"grant_type": "refresh_token", "refresh_token": offline, "scope": REFRESH_SCOPE},
        )
        try:
            body = r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if r.status_code == httpx.codes.OK and body.get("access_token"):
            new = body.get("refresh_token")
            return Renewed(str(body["access_token"]), str(new) if new else None)
        if body.get("error") == "invalid_grant":
            raise GrantEndedError("standing grant is missing or ended")
        raise GrantMissingError("the grant was not renewed", "ASSIST-GRANT-IDP")

    async def step(
        self, subject: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, float]:
        """A token for exactly `target`, for the grant's person; (token, expiry)."""
        raw, claims = await self.checked_step(subject, person, target, scope)
        return raw, float(claims["exp"])

    async def checked_step(
        self, subject: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, dict[str, Any]]:
        """As `step`, with the claims of the token as checked against the provider's keys.

        `subject` is the gate's own access token from a renewal of the person's grant.
        """
        if scope and scope != _own_scope(target):
            # The kit asks for `aud-<audience>` alone; nothing else is requested.
            raise GrantMissingError("only the audience's own scope", "ASSIST-GRANT-EXCHANGE")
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

    async def end(self, offline: str) -> str | None:
        """End a session at the provider. None: done; else why it may still live.

        Done is also what asking again would not change: the provider does not know the
        token (`UNKNOWN_TOKEN`), or it ends no sessions on request (404, 405). A refused
        client, a failure or no answer says nothing of the session.
        """
        try:
            async with asyncio.timeout(PROVIDER_S):
                r = await self._post(
                    "revoke", {"token": offline, "token_type_hint": "refresh_token"}
                )
        except (GrantMissingError, TimeoutError):
            log.warning("a session was not ended: no answer of the identity provider")
            return "no_answer"
        if r.status_code in ENDED:
            return None
        try:
            error = r.json()["error"]
        except (ValueError, KeyError, TypeError):
            error = ""
        if r.status_code == httpx.codes.BAD_REQUEST and error in UNKNOWN_TOKEN:
            return None
        named = isinstance(error, str) and re.fullmatch(r"[a-z_]{1,64}", error)
        why = str(error) if named else f"http_{r.status_code}"
        log.warning("a session was not ended: the identity provider said %s", why)
        return why


@dataclass(frozen=True)
class _Kept:
    """A token the gate keeps for its short lifetime, and the grant it came from."""

    raw: str = field(repr=False)
    expires: float
    claims: dict[str, Any] = field(repr=False)
    source: str


class RegistryGrants:
    """The gate's side: grants for the registry and tokens from them.

    The further audiences (tool servers, Flow, people) take the person's registry
    grant if there is one. Without one they take the delegation `assist.tools`, but
    only for a person who never gave a registry grant: `store.ever` finds a grant
    that is kept, also revoked or run out, or the end the gate or assist-api noted
    of one. The registry itself is never reached with a delegation.
    """

    def __init__(
        self,
        store: GrantStore,
        sealed: SealedStore | TransitSealer,
        exchange: GateExchange,
        *,
        target: str = REGISTRY,
        clock: Callable[[], float] = time.time,
        window_s: float | None = None,
        delegations: Delegated | None = None,
    ) -> None:
        self.store, self.exchange = store, exchange
        self.sessions = GrantSessions(sealed, exchange, delegations.lost if delegations else None)
        self.target, self.clock = target, clock
        # With a window every grant ends by itself after it (profile kritis);
        # None: a standing grant that lasts while the provider keeps the session.
        # A delegation taken in its place counts no longer than that either.
        self.window_s = window_s
        self.delegations = delegations
        # (person, audience) -> the token
        self._cache: dict[tuple[str, str], _Kept] = {}
        # Further audiences the same grant may be exchanged for: audience -> scope.
        self._audiences: dict[str, str] = {}
        # person -> (code shown, request id, monotonic end of the request)
        self._asking: dict[str, tuple[str, str, float]] = {}

    async def grant(self, person: str, code: str, verifier: str, redirect_uri: str) -> None:
        """Keep the grant of a code, only if the code belongs to `person`."""
        subject, offline = await self.exchange.redeem(code, verifier, redirect_uri)
        if subject != person:
            await self.sessions.discard(self.store, subject, offline)
            raise GrantMissingError("the code is another person's", "ASSIST-GRANT-PERSON")
        await self.keep(person, offline)

    async def keep(self, person: str, offline: str) -> None:
        """Seal and store an offline token the provider issued for `person`.

        Called after the provider confirmed the person (code flow above); the
        development harness calls it with a token of a password sign-in.
        """
        gid = uuid.uuid4().hex
        row = await self.sessions.seal(gid, person, self.target, offline)
        expires = None if self.window_s is None else self.clock() + self.window_s
        try:
            async with self.store.locked(person) as rows:
                old = self._mine(await rows.standing(person))
                ending = None if old is None else await self.sessions.open(old)
                await rows.put(person, self.target, gid, row, expires)
                # The old session ends, unless the new grant or another one uses it.
                if ending is not None and not await self.sessions.last(
                    rows, person, ending, for_new=True
                ):
                    ending = None
        except Exception:
            await self.sessions.discard(self.store, person, offline)  # nobody would hold it
            raise
        self.forget(person)
        if ending is not None:
            await self.sessions.finish(self.store, person, ending)

    def _mine(self, standing: list[Held]) -> Held | None:
        """The registry grant among the person's tokens, one that no longer runs too."""
        return next(
            (h for h in standing if (h.table, h.binding) == (REGISTRY_GRANT, self.target)), None
        )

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
            await self.sessions.discard(self.store, subject, offline)
            return False
        await self.keep(person, offline)
        return True

    async def _subject(self, person: str) -> tuple[str, str] | None:
        """The gate's access token and the grant it is from; None: there is none, or it is lost."""
        async with self.store.locked(person, renewal=True) as rows:
            held = self._mine(await rows.standing(person))
            if held is None or not held.running:
                return None
            try:
                access = await self.sessions.renew(rows, held)
            except GrantEndedError:
                return None
            return None if access is None else (access, held.id)

    async def revoke(self, person: str) -> None:
        """The person ends the grant: the row goes, the session with its last grant."""
        token = None
        async with self.store.locked(person) as rows:
            held = self._mine(await rows.standing(person))
            if held is not None:
                token = await self.sessions.open(held)
                await rows.drop(held, lost=False)
                if token is not None and not await self.sessions.last(rows, person, token):
                    token = None
        self.forget(person)
        if token is not None:
            await self.sessions.finish(self.store, person, token)

    async def leave(self, person: str) -> None:
        """The person left: every session of theirs ends, delegations included."""
        await self.sessions.leave(self.store, person)
        self.forget(person)

    async def _stands(self, person: str, audience: str, source: str) -> bool:
        """Whether the very grant a token came from still gives one for the audience."""
        entry = await self.store.get(person, self.target)
        if entry is not None:
            return entry[0] == source
        if not await self._delegable(person, audience) or self.delegations is None:
            return False
        return await self.delegations.serves(person, source, TOOLS, self.window_s)

    async def _delegable(self, person: str, audience: str) -> bool:
        return audience != self.target and not await self.store.ever(person, self.target)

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
        # A withdrawal still counts: the grant of the token must exist for every use.
        if (
            cached is not None
            and cached.expires - MARGIN_S > self.clock()
            and await self._stands(person, aud, cached.source)
        ):
            return cached.raw
        # Only this token: one for another service may be in use by a call at the same time.
        self._cache.pop((person, aud), None)
        subject = await uninterrupted(self._subject(person))
        if subject is None and await self.collect(person):
            subject = await uninterrupted(self._subject(person))
        if subject is None and self.delegations is not None and await self._delegable(person, aud):
            subject = await self.delegations.redeem(person, TOOLS, self.window_s)
        if subject is None:
            raise GrantMissingError("no grant for this service")
        access, source = subject
        raw, claims = await self.exchange.checked_step(
            access, person, aud, self._audiences.get(aud, "")
        )
        if not await self._stands(person, aud, source):
            raise GrantMissingError("the grant was withdrawn")
        self._cache[(person, aud)] = _Kept(raw, float(claims["exp"]), claims, source)
        return raw

    def claims(self, token: str) -> dict[str, Any]:
        """The checked claims of a token this gate holds for a person (never read unchecked).

        Only a token `token()` handed out and still keeps has claims here; any other
        is refused, so nothing is ever taken from a token whose signature was not checked.
        """
        for kept in self._cache.values():
            if kept.raw == token:
                return dict(kept.claims)
        raise GrantMissingError("the token is not one the gate holds", "ASSIST-GRANT-EXCHANGE")
