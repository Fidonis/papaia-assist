"""Sessions of the pages on the server behind an opaque id (ASS-03, SE-56; ADR 0061).

The browser's cookie holds a random id of 256 bits and nothing else. The
store keeps the digest of that id, digests of the person and of the identity
provider's session, and the access, refresh and id tokens sealed with
AES-256-GCM under a key derived from the sign-in's key of the process: a copy
of the store opens nothing, and a row moved to another id does not open.

The id rotates on every sign-in and on every refresh of the access token; the
row of the old id is gone before the new one is handed out, so a stolen old id
is refused. Sign-out, the provider's end of the session (back-channel logout),
a refused refresh and the end of the session's lifetime delete the row; every
sign-in purges what expired meanwhile. Each change leaves one `papaia.audit/1`
row; no row ever holds a token or the id.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.auth.audit import API_CLIENT, AuditLog
from app.auth.sealed import SealedRow, SealedStore, SealError

# 32 bytes of the operating system's CSPRNG, base64url without padding.
SESSION_ID_BYTES = 32
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{43}")
# The access token is renewed when it has this little left (it lives 300 s at most).
REFRESH_AHEAD_S = 30
# Upper bound of a session whatever the provider grants (as the id token's cookie before).
SESSION_MAX_S = 36000
# Bound of a token the provider hands out; anything longer is refused.
MAX_TOKEN = 16 * 1024
SEAL_TARGET = "assist-web-session-v1"


class SessionError(Exception):
    """The provider's answer cannot start or renew a session."""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def session_key(process_key: bytes) -> bytes:
    """The sealing key of the sessions, derived from the sign-in's key of the process."""
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=b"assist-web-session-v1"
    ).derive(process_key)


def claims_of(token: str) -> dict[str, Any]:
    """`sub` and `sid` of an access token straight from the provider's token endpoint.

    The token came over the back channel in exchange for the code or refresh
    token, so its claims serve to file the session; every request still runs it
    through the full check chain.
    """
    parts = token.split(".")
    if len(parts) != 3:  # noqa: PLR2004
        raise SessionError("the access token is not a JWT")
    try:
        data = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (binascii.Error, ValueError) as exc:
        raise SessionError("the access token's claims do not read") from exc
    if not isinstance(data, dict) or not isinstance(data.get("sub"), str) or not data["sub"]:
        raise SessionError("the access token names no subject")
    sid = data.get("sid")
    return {"sub": data["sub"], "sid": sid if isinstance(sid, str) and sid else None}


@dataclass(frozen=True)
class TokenSet:
    """What the token endpoint answered, checked for type and size."""

    access: str
    expires_in: int
    refresh: str = ""
    refresh_expires_in: int = 0
    id_token: str = ""

    @classmethod
    def from_response(cls, data: object) -> TokenSet:
        if not isinstance(data, dict):
            raise SessionError("the token endpoint answered no object")

        def text(name: str, *, required: bool = False) -> str:
            value = data.get(name, "")
            if value is None:
                value = ""
            if not isinstance(value, str) or len(value) > MAX_TOKEN or (required and not value):
                raise SessionError(f"{name} missing or malformed")
            return value

        def seconds(name: str, default: int) -> int:
            value = data.get(name, default)
            if type(value) is not int or not 0 <= value <= SESSION_MAX_S:
                raise SessionError(f"{name} malformed")
            return value

        return cls(
            access=text("access_token", required=True),
            expires_in=seconds("expires_in", 300),
            refresh=text("refresh_token"),
            refresh_expires_in=seconds("refresh_expires_in", 0),
            id_token=text("id_token"),
        )


@dataclass(frozen=True)
class SessionRow:
    id_hash: str
    person_ref: str
    sid_ref: str
    sealed: SealedRow
    refresh_at: float
    expires_at: float


class SessionRows(Protocol):
    async def put(self, row: SessionRow) -> None: ...

    async def get(self, id_hash: str) -> SessionRow | None: ...

    async def take(self, id_hash: str) -> SessionRow | None:
        """Delete the row and return it; of two callers only one gets it."""
        ...

    async def end_sid(self, sid_ref: str) -> list[str]:
        """Delete the rows of one provider session; the person digests of the deleted rows."""
        ...

    async def end_person(self, person_ref: str) -> int: ...

    async def purge(self, now: float) -> int: ...


@dataclass
class MemorySessionRows:
    """The store of a single process without assist-db (development, tests)."""

    rows: dict[str, SessionRow] = field(default_factory=dict)

    async def put(self, row: SessionRow) -> None:
        self.rows[row.id_hash] = row

    async def get(self, id_hash: str) -> SessionRow | None:
        return self.rows.get(id_hash)

    async def take(self, id_hash: str) -> SessionRow | None:
        return self.rows.pop(id_hash, None)

    async def end_sid(self, sid_ref: str) -> list[str]:
        gone = [k for k, r in self.rows.items() if r.sid_ref == sid_ref]
        return [self.rows.pop(k).person_ref for k in gone]

    async def end_person(self, person_ref: str) -> int:
        gone = [k for k, r in self.rows.items() if r.person_ref == person_ref]
        for k in gone:
            del self.rows[k]
        return len(gone)

    async def purge(self, now: float) -> int:
        gone = [k for k, r in self.rows.items() if r.expires_at <= now]
        for k in gone:
            del self.rows[k]
        return len(gone)


@dataclass(frozen=True)
class Opened:
    """An open session: the token for this request and, after a refresh, the new id."""

    token: str
    renewed: str | None = None
    max_age: int = 0


Refresh = Callable[[str], Awaitable[TokenSet]]


class WebSessions:
    def __init__(
        self,
        rows: SessionRows,
        key: bytes,
        *,
        refresh: Refresh | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.rows = rows
        self._seal = SealedStore(key)
        self._refresh = refresh
        self._clock = clock

    def _row(self, session_id: str, tokens: TokenSet) -> tuple[SessionRow, int]:
        claims = claims_of(tokens.access)
        now = self._clock()
        life = tokens.refresh_expires_in if tokens.refresh else tokens.expires_in
        if tokens.refresh and life == 0:
            # The provider sets no end to its refresh token: the module's own bound.
            life = SESSION_MAX_S
        life = min(max(life, tokens.expires_in), SESSION_MAX_S)
        id_hash, person_ref = digest(session_id), digest(claims["sub"])
        secret = json.dumps(
            {
                "sub": claims["sub"],
                "sid": claims["sid"],
                "access": tokens.access,
                "refresh": tokens.refresh,
                "id_token": tokens.id_token,
            }
        ).encode()
        sealed = self._seal.seal(
            grant_id=id_hash, person=person_ref, target=SEAL_TARGET, secret=secret
        )
        row = SessionRow(
            id_hash=id_hash,
            person_ref=person_ref,
            sid_ref=digest(claims["sid"]) if claims["sid"] else "",
            sealed=sealed,
            refresh_at=now + max(tokens.expires_in - REFRESH_AHEAD_S, 0),
            expires_at=now + life,
        )
        return row, life

    def _open(self, row: SessionRow) -> dict[str, Any]:
        raw = self._seal.open(
            row.sealed, grant_id=row.id_hash, person=row.person_ref, target=SEAL_TARGET
        )
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise SealError("sealed session is not an object")
        return data

    async def start(
        self,
        tokens: TokenSet,
        *,
        audit: AuditLog,
        correlation_id: str,
        previous: str | None = None,
    ) -> tuple[str, int]:
        """A new session for a fresh sign-in; the browser's session before it ends."""
        if previous is not None:
            await self.end(previous, audit=audit, correlation_id=correlation_id)
        purged = await self.rows.purge(self._clock())
        if purged:
            audit.sessions_purged(correlation_id=correlation_id, count=purged)
        session_id = secrets.token_urlsafe(SESSION_ID_BYTES)
        row, life = self._row(session_id, tokens)
        await self.rows.put(row)
        audit.person_operation(
            sub=claims_of(tokens.access)["sub"],
            correlation_id=correlation_id,
            client=API_CLIENT,
            operation="session_start",
            effect="write",
        )
        return session_id, life

    async def open(self, session_id: str, *, audit: AuditLog, correlation_id: str) -> Opened | None:
        """The access token of a session, renewed and rotated when it runs out."""
        if not SESSION_ID.fullmatch(session_id):
            return None
        id_hash = digest(session_id)
        row = await self.rows.get(id_hash)
        if row is None:
            return None
        now = self._clock()
        try:
            data = self._open(row)
        except (SealError, ValueError):
            # Moved to another id or sealed by an earlier process: never usable again.
            if await self.rows.take(id_hash) is not None:
                audit.sessions_purged(correlation_id=correlation_id, count=1)
            return None
        if row.expires_at <= now:
            if await self.rows.take(id_hash) is not None:
                self._ended(audit, data, correlation_id)
            return None
        if row.refresh_at > now:
            return Opened(str(data["access"]))
        return await self._renew(id_hash, data, audit=audit, correlation_id=correlation_id)

    async def alive(self, session_id: str) -> bool:
        """The session still holds without a refresh: neither ended nor due for one.

        For a request that stays open (the chat window's event stream): it ends
        here, and the browser's next request renews the session as any page does.
        """
        if not SESSION_ID.fullmatch(session_id):
            return False
        row = await self.rows.get(digest(session_id))
        now = self._clock()
        return row is not None and row.expires_at > now and row.refresh_at > now

    async def _renew(
        self, id_hash: str, data: dict[str, Any], *, audit: AuditLog, correlation_id: str
    ) -> Opened | None:
        # The old row goes first: of two requests with the same id only one renews.
        if await self.rows.take(id_hash) is None:
            return None
        sub = str(data["sub"])
        refresh = str(data.get("refresh") or "")
        if not refresh or self._refresh is None:
            self._ended(audit, data, correlation_id)
            return None
        try:
            tokens = await self._refresh(refresh)
            if claims_of(tokens.access)["sub"] != sub:
                raise SessionError("the refreshed token names another person")
            if not tokens.id_token:
                tokens = replace(tokens, id_token=str(data.get("id_token") or ""))
        except SessionError:
            # Account disabled, session ended at the provider: the session is over.
            self._ended(audit, data, correlation_id)
            return None
        session_id = secrets.token_urlsafe(SESSION_ID_BYTES)
        row, life = self._row(session_id, tokens)
        await self.rows.put(row)
        audit.person_operation(
            sub=sub,
            correlation_id=correlation_id,
            client=API_CLIENT,
            operation="session_refresh",
            effect="write",
        )
        return Opened(tokens.access, session_id, life)

    async def end(self, session_id: str, *, audit: AuditLog, correlation_id: str) -> str:
        """Sign-out: delete the row; the id token for the provider's logout, if one was kept."""
        if not SESSION_ID.fullmatch(session_id):
            return ""
        row = await self.rows.take(digest(session_id))
        if row is None:
            return ""
        try:
            data = self._open(row)
        except (SealError, ValueError):
            audit.sessions_purged(correlation_id=correlation_id, count=1)
            return ""
        self._ended(audit, data, correlation_id)
        return str(data.get("id_token") or "")

    @staticmethod
    def _ended(audit: AuditLog, data: dict[str, Any], correlation_id: str) -> None:
        audit.person_operation(
            sub=str(data["sub"]),
            correlation_id=correlation_id,
            client=API_CLIENT,
            operation="session_end",
            effect="delete",
        )

    async def end_provider_session(self, *, sub: str, sid: str | None) -> int:
        """The provider ended one session (`sid`) or every session of the person.

        The back-channel logout already wrote its row (`session_end`); the rows
        deleted here are part of that one operation.
        """
        if sid is not None:
            return len(await self.rows.end_sid(digest(sid)))
        return await self.rows.end_person(digest(sub))
