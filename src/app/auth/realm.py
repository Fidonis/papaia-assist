"""Person and roles from the identity provider (F-ASS-02; security 1.2, 1.3, 1.12, 2.1).

Every request of assist-api is checked by the kit's check chain
(`papaia_kit.authz.CheckChain`) against the realm keys: exactly the audience
`assist-api`, `azp` in the allow list, the identity kind person, the signed
revocation list of papaia-lifecycle, one of the module roles in the flat
`roles` claim (realm roles `assist-member`, `assist-admin`) and the effect of
the request released for the `azp`. The person is the token's `sub` and
nothing else; roles are never read from client roles, the `scope` claim or a
store of the module.

The identity provider ends sessions through OpenID Connect Back-Channel
Logout 1.0: the logout token names the session (`sid`) or the person
(`sub`). Tokens of an ended session are refused until they expire.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jwt
from papaia_kit.authz import (
    ALGORITHMS,
    LEEWAY_SECONDS,
    MAX_TOKEN_LENGTH,
    AuditSink,
    AuthzDenied,
    AzpAllowList,
    CheckChain,
    Effect,
    KeyProvider,
    Request,
    RevocationSource,
    RevocationsUnavailableError,
    ServerConfig,
    Trust,
)
from papaia_kit.errors import normalize_correlation_id

from app.api.auth import AuthError, Caller
from app.auth.audit import CATALOG_ID, WRITER, AuditLog

log = logging.getLogger(__name__)

AUDIENCE = "assist-api"
MODULE_ROLES = frozenset({"assist-member", "assist-admin"})
# The allow list of the realm sync is looked at again at most this often.
ALLOWLIST_RELOAD_S = 15.0
BCL_EVENT = "http://schemas.openid.net/event/backchannel-logout"
# The identity provider marks its logout tokens with this `typ` claim.
LOGOUT_TYP = "Logout"
# Tokens of the realm live at most 300 s (security 1.12); an ended session is
# remembered past that, so no token issued before the logout outlives it.
ENDED_KEEP_S = 300 + 2 * LEEWAY_SECONDS
MAX_ENDED = 100_000
MAX_NAME = 80
MAX_EMAIL = 254
_EMAIL = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?"
)


def verified_email(claims: Mapping[str, Any]) -> str:
    """The address only when the identity provider marks it verified, else empty."""
    email = claims.get("email")
    if claims.get("email_verified") is not True or not isinstance(email, str):
        return ""
    if len(email) > MAX_EMAIL or not _EMAIL.fullmatch(email):
        return ""
    return email


_EFFECTS = {"GET": Effect.READ, "HEAD": Effect.READ, "DELETE": Effect.DELETE}


def effect_of(method: str) -> Effect:
    """The effect of an HTTP request as the allow list names it."""
    return _EFFECTS.get(method.upper(), Effect.WRITE)


def allowlist_with_own_client(
    document: Mapping[str, Any] | None, *, own_client: str = AUDIENCE
) -> AzpAllowList:
    """The realm sync's allow list, plus the module's own sign-in client.

    The pages sign in with the module's own client, whose tokens carry
    `azp` = the module's audience; every other caller (another module's
    exchanged token) needs its entry in `azp-allowlist.json`.
    """
    audiences: dict[str, dict[str, list[str]]] = {}
    if document is not None:
        AzpAllowList.from_dict(document)  # strict check of the file as given
        for audience, clients in dict(document.get("audiences", {})).items():
            audiences[audience] = {c: list(e) for c, e in dict(clients).items()}
    own = audiences.setdefault(own_client, {})
    own[own_client] = [e.value for e in Effect]
    return AzpAllowList.from_dict({"version": 1, "audiences": audiences})


def realm_chain(
    issuer: str,
    keys: KeyProvider,
    *,
    allowlist: AzpAllowList,
    revocations: RevocationSource,
    audit: AuditSink,
    clock: Callable[[], float] = time.time,
) -> CheckChain:
    config = ServerConfig(
        audience=AUDIENCE, issuer=issuer, trust=Trust.ADDON, writer=WRITER, allowlist=allowlist
    )
    return CheckChain(config, keys, audit=audit, revocations=revocations, clock=clock)


class AllowListFile:
    """The realm sync's allow list of assist-api, read again when the core replaces it.

    The core writes `azp-allowlist.json` after the add-on is up and replaces it by a
    rename whenever a pairing changes; the folder is mounted, so the new
    file shows. The file is looked at again at most every `every_s` seconds and read
    only when it changed. A missing or invalid file releases the module's own sign-in
    client alone (fail closed); each change of that state is logged, never the content.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        own_client: str = AUDIENCE,
        clock: Callable[[], float] = time.time,
        every_s: float = ALLOWLIST_RELOAD_S,
    ) -> None:
        self.path, self.own_client = Path(path), own_client
        self._clock, self._every = clock, every_s
        # The list of a missing or invalid file: the own sign-in client alone.
        self.closed = allowlist_with_own_client(None, own_client=own_client)
        self._current = self.closed
        self._seen: tuple[int, int, int] | str | None = "unread"
        self._checked: float | None = None
        self._lock = threading.Lock()

    def current(self) -> AzpAllowList:
        """The list in force; the same object until the file changes."""
        with self._lock:
            now = self._clock()
            if self._checked is not None and now - self._checked < self._every:
                return self._current
            self._checked = now
            try:
                st = self.path.stat()
            except FileNotFoundError:
                stamp: tuple[int, int, int] | str | None = None
            except OSError:
                stamp = "unreadable"
            else:
                stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
            if stamp == self._seen:
                return self._current
            self._seen = stamp
            self._current = self._read(stamp)
            return self._current

    def _read(self, stamp: tuple[int, int, int] | str | None) -> AzpAllowList:
        if stamp is None:
            log.warning("azp allow list %s is missing: own sign-in client only", self.path)
            return self.closed
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
            allowlist = allowlist_with_own_client(document, own_client=self.own_client)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            log.warning(
                "azp allow list %s refused (%s): own sign-in client only",
                self.path,
                type(exc).__name__,
            )
            return self.closed
        log.info(
            "azp allow list %s read: %d client(s) released",
            self.path,
            len(allowlist.clients(AUDIENCE)),
        )
        return allowlist


class ReloadingChain:
    """The kit's check chain with the allow list the file holds at the time.

    The kit keeps the allow list in its frozen server configuration, so a changed list
    builds a new chain with the same keys, revocation source and audit sink. A list the
    chain refuses (`ValueError`, such as a chain holder without an origin) counts as
    invalid: the own sign-in client alone. A bad issuer still stops the start.
    """

    def __init__(self, build: Callable[[AzpAllowList], CheckChain], source: AllowListFile) -> None:
        self._build, self._source = build, source
        self._closed = build(source.closed)
        self._list: AzpAllowList | None = None
        self._chain = self._closed
        self._lock = threading.Lock()
        self._refresh()

    def _refresh(self) -> None:
        current = self._source.current()
        if current is self._list:
            return
        chain = self._closed
        if current is not self._source.closed:
            try:
                chain = self._build(current)
            except ValueError as exc:
                log.warning(
                    "azp allow list refused by the check chain (%s): own sign-in client only",
                    type(exc).__name__,
                )
        self._list, self._chain = current, chain

    def check(self, token: str, request: Request) -> Any:
        with self._lock:
            self._refresh()
            chain = self._chain
        return chain.check(token, request)


def _payload(token: str) -> dict[str, Any]:
    """Claims of a token the chain has just verified (signature already checked)."""
    part = token.split(".")[1]
    data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    return dict(data) if isinstance(data, dict) else {}


class EndedSessions:
    """Sessions the identity provider ended, kept until their tokens expired."""

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._sids: dict[str, float] = {}
        self._persons: dict[str, float] = {}
        self._lock = threading.Lock()

    def end(self, *, sub: str, sid: str | None) -> None:
        """End one session (`sid`) or every session the person had so far."""
        now = self._clock()
        with self._lock:
            self._prune(now)
            if sid is not None:
                self._sids[sid] = now
            else:
                self._persons[sub] = now

    def ended(self, *, sub: str, sid: str | None, issued_at: int) -> bool:
        with self._lock:
            if sid is not None and sid in self._sids:
                return True
            since = self._persons.get(sub)
            return since is not None and issued_at <= since

    def _prune(self, now: float) -> None:
        for table in (self._sids, self._persons):
            for key in [k for k, at in table.items() if now - at > ENDED_KEEP_S]:
                del table[key]
            while len(table) >= MAX_ENDED:
                del table[next(iter(table))]


class RealmVerifier:
    """The verifier of assist-api: the kit's check chain plus the ended sessions."""

    def __init__(
        self,
        chain: CheckChain | ReloadingChain,
        *,
        ended: EndedSessions,
        catalog_id: str = CATALOG_ID,
    ) -> None:
        self.chain, self.ended, self.catalog_id = chain, ended, catalog_id

    def verify(
        self,
        token: str,
        *,
        effect: Effect | str = Effect.READ,
        correlation_id: str | None = None,
    ) -> Caller:
        request = Request(
            catalog_id=self.catalog_id,
            operation="request",
            effect=effect,
            roles=MODULE_ROLES,
            correlation_id=correlation_id,
        )
        try:
            principal = self.chain.check(token, request)
        except AuthzDenied as exc:
            raise AuthError(str(exc.reason), status=exc.status) from None
        except RevocationsUnavailableError:
            # A revocation list is there, but none verified yet: nobody can be checked.
            raise AuthError("no revocation list verified", status=503) from None
        claims = _payload(token)
        sid = claims.get("sid") if isinstance(claims.get("sid"), str) else None
        if self.ended.ended(sub=principal.sub, sid=sid, issued_at=principal.issued_at):
            raise AuthError("session ended at the identity provider")
        name = claims.get("name") or claims.get("preferred_username") or ""
        signed_in = claims.get("auth_time")
        return Caller(
            principal.sub,
            principal.roles & MODULE_ROLES,
            str(name)[:MAX_NAME] if isinstance(name, str) else "",
            signed_in if type(signed_in) is int and signed_in >= 0 else None,
            principal.azp,
            verified_email(claims),
        )


class LogoutError(ValueError):
    pass


class LogoutTokens:
    """Checks logout tokens (OpenID Connect Back-Channel Logout 1.0, section 2.6)."""

    def __init__(
        self,
        keys: KeyProvider,
        *,
        issuer: str,
        client_id: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._keys, self._issuer, self._client = keys, issuer, client_id
        self._clock = clock

    @property
    def client_id(self) -> str:
        return self._client

    def check(self, token: str) -> tuple[str, str | None]:
        """(sub, sid) of a valid logout token; LogoutError otherwise."""
        if not token or len(token) > MAX_TOKEN_LENGTH or token.count(".") != 2:  # noqa: PLR2004
            raise LogoutError("malformed")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise LogoutError("malformed") from None
        alg, kid = header.get("alg"), header.get("kid")
        if alg not in ALGORITHMS or not isinstance(kid, str) or "crit" in header:
            raise LogoutError("header")
        key = self._keys.key_for(kid)
        if key is None:
            raise LogoutError("unknown key")
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key.key,
                algorithms=[alg],
                audience=self._client,
                issuer=self._issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["iss", "aud", "iat", "jti"]},
            )
        except (jwt.PyJWTError, binascii.Error, ValueError):
            raise LogoutError("claims") from None
        return self._fields(claims)

    def _fields(self, claims: Mapping[str, Any]) -> tuple[str, str | None]:
        events = claims.get("events")
        if not isinstance(events, dict) or not isinstance(events.get(BCL_EVENT), dict):
            raise LogoutError("events")
        if "nonce" in claims:
            raise LogoutError("nonce")
        if claims.get("typ", LOGOUT_TYP) != LOGOUT_TYP:
            raise LogoutError("typ")  # an access or id token is no logout token
        iat = claims.get("iat")
        if not isinstance(iat, int) or iat > self._clock() + LEEWAY_SECONDS:
            raise LogoutError("iat")
        sub, sid = claims.get("sub"), claims.get("sid")
        for value in (sub, sid):
            if value is not None and (
                not isinstance(value, str) or not value or len(value) > 255  # noqa: PLR2004
            ):
                raise LogoutError("identity")
        if not isinstance(sub, str):
            # The audit row names the person; the realm always sends `sub`.
            raise LogoutError("identity")
        return sub, sid if isinstance(sid, str) else None


@dataclass
class BackChannelLogout:
    tokens: LogoutTokens
    ended: EndedSessions
    audit: AuditLog

    def handle(self, token: str, *, correlation_id: str | None) -> tuple[str, str | None]:
        """End the session the logout token names; its person and provider session."""
        sub, sid = self.tokens.check(token)
        self.ended.end(sub=sub, sid=sid)
        self.audit.session_ended(
            sub=sub,
            correlation_id=normalize_correlation_id(correlation_id),
            client=self.tokens.client_id,
        )
        return sub, sid
