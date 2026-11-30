"""Delegations held by assist-gate (sicherheit 1.10; PLT-58, ME-14; F-ASS-07).

A delegation is the offline token of one person at the client `assist-gate`
with declared purposes. The gate alone redeems the code of the grant (with
its client secret) and so alone ever holds the token in plain text. It keeps
it sealed; the associated data binds the delegation, the person and the
sorted purposes, so a database writer cannot widen the purposes of a row.

Revocation goes per purpose through the holder: a purpose is taken out and
the token sealed anew for the rest; when no purpose is left the token is
revoked at the identity provider (RFC 7009) and the row deleted. The consent
of the client is never removed for this, so other delegations of the person
stay valid (ISB-S09).

`flow.run` is held by Flow, never here.
"""

from __future__ import annotations

import inspect
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from app.auth.sealed import SealedRow, SealedStore, SealError
from app.auth.transit import TransitSealer

PURPOSES = ("assist.event", "assist.tools", "assist.room-check")
FRESH_S = 300.0  # max_age of the grant's sign-in
DAY_S = 86_400.0
MAX_DAYS = 365


class DelegationError(PermissionError):
    def __init__(self, message: str, code: str = "ASSIST-DELEGATION-GRANT") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Delegation:
    id: str
    person: str
    purposes: frozenset[str]
    granted_at: float
    expires_at: float
    sealed: SealedRow
    last_redeemed_at: float | None = None

    def public(self) -> dict[str, Any]:
        """What the person and Mein Bereich see: no token, no sealed bytes."""
        return {
            "id": self.id,
            "purposes": sorted(self.purposes),
            "granted_at": self.granted_at,
            "expires_at": self.expires_at,
            "last_redeemed_at": self.last_redeemed_at,
        }


class DelegationStore(Protocol):
    async def put(self, row: Delegation, *, replaces: str | None) -> None: ...

    async def of(self, person: str) -> list[Delegation]: ...

    async def update(self, row: Delegation) -> None: ...

    async def delete(self, delegation_id: str) -> None: ...


@dataclass
class MemoryDelegationStore:
    rows: dict[str, Delegation] = field(default_factory=dict)

    async def put(self, row: Delegation, *, replaces: str | None) -> None:
        if replaces is not None:
            self.rows.pop(replaces, None)
        self.rows[row.id] = row

    async def of(self, person: str) -> list[Delegation]:
        return sorted(
            (r for r in self.rows.values() if r.person == person), key=lambda r: r.granted_at
        )

    async def update(self, row: Delegation) -> None:
        self.rows[row.id] = row

    async def delete(self, delegation_id: str) -> None:
        self.rows.pop(delegation_id, None)


class Provider(Protocol):
    async def redeem_claims(
        self, code: str, verifier: str, redirect_uri: str
    ) -> tuple[dict[str, Any], str]: ...

    async def end(self, offline: str) -> None: ...


def _binding(purposes: frozenset[str]) -> str:
    return "delegation:" + ",".join(sorted(purposes))


async def _maybe(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def check_purposes(purposes: frozenset[str]) -> None:
    if not purposes or not purposes <= set(PURPOSES):
        raise DelegationError("only the purposes of assist-gate", "ASSIST-DELEGATION-PURPOSE")


class GateDelegations:
    def __init__(
        self,
        store: DelegationStore,
        sealed: SealedStore | TransitSealer,
        provider: Provider,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store, self.sealed, self.provider, self.clock = store, sealed, provider, clock

    async def _seal(self, did: str, person: str, purposes: frozenset[str], token: str) -> Any:
        return await _maybe(
            self.sealed.seal(
                grant_id=did, person=person, target=_binding(purposes), secret=token.encode()
            )
        )

    async def _open(self, row: Delegation) -> str | None:
        try:
            opened = self.sealed.open(
                row.sealed, grant_id=row.id, person=row.person, target=_binding(row.purposes)
            )
            return bytes(await _maybe(opened)).decode()
        except SealError:
            return None

    async def grant(
        self,
        person: str,
        code: str,
        verifier: str,
        redirect_uri: str,
        *,
        purposes: frozenset[str],
        max_days: int,
    ) -> Delegation:
        """Keep the delegation of a code of `person`'s fresh sign-in, for `max_days`."""
        claims, offline = await self.provider.redeem_claims(code, verifier, redirect_uri)
        now = self.clock()
        try:
            check_purposes(purposes)
            if type(max_days) is not int or not 1 <= max_days <= MAX_DAYS:
                raise DelegationError(
                    "lifetime outside 1 to 365 days", "ASSIST-DELEGATION-LIFETIME"
                )
            if claims.get("sub") != person:
                raise DelegationError("the code is another person's", "ASSIST-GRANT-PERSON")
            auth_time = claims.get("auth_time")
            if not isinstance(auth_time, int | float) or not now - FRESH_S <= auth_time <= now + 5:
                raise DelegationError("the sign-in is not fresh", "ASSIST-DELEGATION-FRESH")
        except DelegationError:
            await self.provider.end(offline)
            raise
        did = uuid.uuid4().hex
        row = Delegation(
            did,
            person,
            purposes,
            now,
            now + max_days * DAY_S,
            await self._seal(did, person, purposes, offline),
        )
        # A new grant of the same purposes replaces the old one and ends its token.
        old = next((r for r in await self.store.of(person) if r.purposes == purposes), None)
        await self.store.put(row, replaces=None if old is None else old.id)
        if old is not None and (token := await self._open(old)) is not None:
            await self.provider.end(token)
        return row

    async def list(self, person: str) -> list[Delegation]:
        now = self.clock()
        return [r for r in await self.store.of(person) if r.expires_at > now]

    async def offline(self, person: str, purpose: str) -> str | None:
        """The token of the person's delegation for `purpose`, unless revoked or ended."""
        for row in await self.list(person):
            if purpose in row.purposes:
                return await self._open(row)
        return None

    async def revoke(self, person: str, delegation_id: str, purpose: str | None = None) -> bool:
        """Take one purpose (or all) out of the person's own delegation; False: not theirs."""
        if purpose is not None:
            check_purposes(frozenset({purpose}))
        row = next((r for r in await self.store.of(person) if r.id == delegation_id), None)
        if row is None or (purpose is not None and purpose not in row.purposes):
            return False
        token = await self._open(row)
        rest = row.purposes - {purpose} if purpose is not None else frozenset()
        if rest and token is not None:
            await self.store.update(
                replace(row, purposes=rest, sealed=await self._seal(row.id, person, rest, token))
            )
            return True
        await self.store.delete(row.id)
        if token is not None:
            await self.provider.end(token)
        return True
