"""Delegations held by assist-gate (sicherheit 1.10; PLT-58, ME-14; F-ASS-07).

A delegation is the offline token of one person at the client `assist-gate`
with declared purposes. The gate alone redeems the code of the grant (with
its own key) and so alone ever holds the token in plain text. It keeps it
sealed; the associated data binds the delegation, the person and the
sorted purposes, so a database writer cannot widen the purposes of a row.

Revocation goes per purpose through the holder: a purpose is taken out and
the token sealed anew for the rest; when no purpose is left the token is
revoked at the identity provider (RFC 7009) and the row deleted. The consent
of the client is never removed for this, so other delegations of the person
stay valid (ISB-S09).

Each purpose serves its own use only: `assist.event` reminders on arrival,
`assist.room-check` the rights check in rooms, `assist.tools` the tools and
workflows of the chat and the check of references (through `RegistryGrants`,
which takes it for a person who never gave a registry grant).

Each use renews the token, which the identity provider accepts only once: the
next one is stored before anything is done with the answer (`renewal`). A
delegation that lost its token is taken out and has to be granted again.

`flow.run` is held by Flow, never here.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from papaia_kit.correlation import new_correlation_id

from app.auth.audit import CATALOG_ID
from app.auth.renewal import (
    DELEGATION,
    GrantEndedError,
    GrantSessions,
    Held,
    HeldRows,
    Locks,
    Renewer,
    uninterrupted,
)
from app.auth.sealed import SealedRow, SealedStore
from app.auth.transit import TransitSealer

TOOLS = "assist.tools"
PURPOSES = ("assist.event", TOOLS, "assist.room-check")
# The text of the grant page a delegation was given under. From 2 on the purpose
# `assist.tools` names tools and workflows in the chat; an older one is none for them.
WORDING = 2
CLIENT = "assist-gate"
FRESH_S = 300.0  # max_age of the grant's sign-in
DAY_S = 86_400.0
MAX_DAYS = 365


class DelegationError(PermissionError):
    def __init__(self, message: str, code: str = "ASSIST-DELEGATION-GRANT") -> None:
        super().__init__(message)
        self.code = code


def binding(purposes: frozenset[str], wording: int) -> str:
    """What the seal binds: the purposes and the text agreed to.

    So nobody widens either in the database.
    """
    head = "delegation" if wording == 1 else f"delegation/{wording}"
    return f"{head}:" + ",".join(sorted(purposes))


@dataclass(frozen=True)
class Delegation:
    id: str
    person: str
    purposes: frozenset[str]
    granted_at: float
    expires_at: float
    sealed: SealedRow
    last_redeemed_at: float | None = None
    wording: int = 1

    def held(self) -> Held:
        bound = binding(self.purposes, self.wording)
        return Held(DELEGATION, self.id, self.person, bound, self.sealed)

    def public(self) -> dict[str, Any]:
        """What the person and Mein Bereich see: no token, no sealed bytes."""
        return {
            "id": self.id,
            "purposes": sorted(self.purposes),
            "granted_at": self.granted_at,
            "expires_at": self.expires_at,
            "last_redeemed_at": self.last_redeemed_at,
        }


class DelegationRows(HeldRows, Protocol):
    """The person's delegations under her lock."""

    async def put(self, row: Delegation, *, replaces: str | None) -> None: ...

    async def of(self, person: str) -> list[Delegation]: ...

    async def update(self, row: Delegation) -> None: ...


class DelegationStore(Protocol):
    async def of(self, person: str) -> list[Delegation]: ...

    def locked(
        self, person: str, *, renewal: bool = False
    ) -> AbstractAsyncContextManager[DelegationRows]:
        """The person's rows; whoever else wants them, in any process, waits.

        `renewal`: the provider is asked under the lock.
        """
        ...


@dataclass
class MemoryDelegationStore:
    rows: dict[str, Delegation] = field(default_factory=dict)
    locks: Locks = field(default_factory=Locks)
    clock: Callable[[], float] = time.time
    beside: Any = None  # the registry grants of the same gate (`MemoryGrantStore.share`)

    @asynccontextmanager
    async def locked(
        self, person: str, *, renewal: bool = False
    ) -> AsyncIterator[MemoryDelegationStore]:
        del renewal
        async with self.locks.held(person):
            yield self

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

    def own(self, person: str) -> list[Held]:
        return [
            replace(r.held(), running=r.expires_at > self.clock())
            for r in self.rows.values()
            if r.person == person
        ]

    async def standing(self, person: str) -> list[Held]:
        return self.own(person) + (self.beside.own(person) if self.beside else [])

    async def drop(self, held: Held, *, lost: bool) -> None:
        if held.table == DELEGATION:
            self.rows.pop(held.id, None)
        else:
            await self.beside.drop(held, lost=lost)

    async def renewed(self, delegation_id: str, sealed: SealedRow) -> bool:
        held = self.rows.get(delegation_id)
        if held is None:
            return False
        self.rows[delegation_id] = replace(held, sealed=sealed, last_redeemed_at=time.time())
        return True


class Provider(Renewer, Protocol):
    async def redeem_claims(
        self, code: str, verifier: str, redirect_uri: str
    ) -> tuple[dict[str, Any], str]: ...


def check_purposes(purposes: frozenset[str]) -> None:
    if not purposes or not purposes <= set(PURPOSES):
        raise DelegationError("only the purposes of assist-gate", "ASSIST-DELEGATION-PURPOSE")


def audit_row(event: str, person: str, delegation_id: str, purpose: str = "") -> dict[str, Any]:
    """The `papaia.audit/1` row of one redemption or of a loss; it never holds a token."""
    lost = event == "delegation_revoked"
    return {
        "event": event,
        "role": "server",
        "correlation_id": new_correlation_id(),
        "sub": person,
        "identity_kind": "person",
        "service_account": None,
        "azp": CLIENT,
        "aud": CLIENT,
        "origin_azp": None,
        "origin_source": None,
        # A redemption names its purpose, as Flow's do.
        "catalog_id": purpose or CATALOG_ID,
        "operation": "delegation.lost" if lost else "delegation.redeem",
        "effect": "delete" if lost else "read",
        "object_ref": {"type": "delegation", "id": delegation_id},
        "result": "allowed",
    }


class GateDelegations:
    def __init__(
        self,
        store: DelegationStore,
        sealed: SealedStore | TransitSealer,
        provider: Provider,
        *,
        clock: Callable[[], float] = time.time,
        audit: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.store, self.provider, self.clock = store, provider, clock
        self.audit = audit
        self.sessions = GrantSessions(sealed, provider, self.lost)

    def lost(self, held: Held) -> None:
        """The provider or a failure ended the delegation, not the person: one row says so."""
        if self.audit is not None and held.table == DELEGATION:
            self.audit(audit_row("delegation_revoked", held.person, held.id))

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
            await self.sessions.discard(self.store, str(claims.get("sub", "")), offline)
            raise
        did = uuid.uuid4().hex
        row = Delegation(
            did,
            person,
            purposes,
            now,
            now + max_days * DAY_S,
            await self.sessions.seal(did, person, binding(purposes, WORDING), offline),
            wording=WORDING,
        )
        # A new grant of the same purposes replaces the old one. The old session ends,
        # unless it is the new one's too: both given in the same browser.
        try:
            async with self.store.locked(person) as rows:
                old = next((r for r in await rows.of(person) if r.purposes == purposes), None)
                ending = None if old is None else await self.sessions.open(old.held())
                await rows.put(row, replaces=None if old is None else old.id)
                if ending is not None and not await self.sessions.last(
                    rows, person, ending, for_new=True
                ):
                    ending = None
        except Exception:
            await self.sessions.discard(self.store, person, offline)  # nobody would hold it
            raise
        if ending is not None:
            await self.sessions.finish(self.store, person, ending)
        return row

    async def list(self, person: str) -> list[Delegation]:
        return [*self._running(await self.store.of(person))]

    def _running(self, rows: Iterable[Delegation]) -> Sequence[Delegation]:
        now = self.clock()
        return [r for r in rows if r.expires_at > now]

    def _serving(
        self, rows: Iterable[Delegation], purpose: str, max_age: float | None
    ) -> Sequence[Delegation]:
        """Those that serve exactly this purpose now, the oldest first."""
        now = self.clock()
        return [
            r
            for r in self._running(rows)
            if purpose in r.purposes
            and (purpose != TOOLS or r.wording >= WORDING)
            and (max_age is None or r.granted_at + max_age > now)
        ]

    async def serves(
        self, person: str, delegation_id: str, purpose: str, max_age: float | None = None
    ) -> bool:
        """Whether this very delegation serves `purpose` now; nothing is redeemed."""
        rows = self._serving(await self.store.of(person), purpose, max_age)
        return any(r.id == delegation_id for r in rows)

    async def subject(self, person: str, purpose: str, max_age: float | None = None) -> str | None:
        """The gate's access token from the person's delegation for `purpose`.

        `max_age`: seconds since the grant, where the use allows less than its term.
        None: there is no such delegation, or it has just been lost. A provider that
        does not answer raises `GrantMissingError` (`ASSIST-GRANT-IDP`); the
        delegation stays then.
        """
        used = await self.redeem(person, purpose, max_age)
        return None if used is None else used[0]

    async def redeem(
        self, person: str, purpose: str, max_age: float | None = None
    ) -> tuple[str, str] | None:
        """As `subject`, with the id of the delegation that was used."""
        return await uninterrupted(self._redeem(person, purpose, max_age))

    async def _redeem(
        self, person: str, purpose: str, max_age: float | None
    ) -> tuple[str, str] | None:
        async with self.store.locked(person, renewal=True) as rows:
            for row in self._serving(await rows.of(person), purpose, max_age):
                with suppress(GrantEndedError):
                    access = await self.sessions.renew(rows, row.held())
                    if access is not None:
                        if self.audit is not None:
                            self.audit(audit_row("delegation_redeemed", person, row.id, purpose))
                        return access, row.id
        return None

    async def revoke(self, person: str, delegation_id: str, purpose: str | None = None) -> bool:
        """Take one purpose (or all) out of the person's own delegation; False: not theirs."""
        if purpose is not None:
            check_purposes(frozenset({purpose}))
        async with self.store.locked(person) as rows:
            row = next((r for r in await rows.of(person) if r.id == delegation_id), None)
            if row is None or (purpose is not None and purpose not in row.purposes):
                return False
            token = await self.sessions.open(row.held())
            rest = row.purposes - {purpose} if purpose is not None else frozenset()
            if rest and token is not None:
                sealed = await self.sessions.seal(row.id, person, binding(rest, row.wording), token)
                await rows.update(replace(row, purposes=rest, sealed=sealed))
                return True
            await rows.drop(row.held(), lost=False)
            # The provider follows with the last grant of the session.
            last = token is not None and await self.sessions.last(rows, person, token)
        if token is not None and last:
            await self.sessions.finish(self.store, person, token)
        return True

    async def leave(self, person: str) -> None:
        """The person left: every session of theirs ends, registry grants included."""
        await self.sessions.leave(self.store, person)
