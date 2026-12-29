"""Renewing a standing grant whose offline token is good for one use (ADR 0039).

The core's realm revokes a refresh token with its first use (`revokeRefreshToken`,
reuse 0): every renewal answers with the next token, and a token presented twice
ends the session, so the grant is gone. Each renewal therefore runs alone per
person, across all processes of the gate, in this order:

1. take the lock of the person and read the grant again,
2. renew it at the provider,
3. store the next token sealed,
4. only then use the access token.

What can go wrong:

- **The provider refuses the token** (`invalid_grant`): ended, run out, used up, or
  from a backup older than the last renewal. The grant is lost and removed at once,
  so every later use says that none is there. With it go the person's other grants
  of the same session at the provider (`session_of`), which is over for all of them.
- **The next token cannot be stored.** The grant is lost; the session is ended,
  unless another grant uses it.
- **No answer, or one that says nothing of the grant** (time-out, server error, a
  refused client, a wrong address). The grant stays and the next use presents the
  stored token again. If the provider had used it up for a request whose answer was
  lost, it refuses now and the grant is lost, as it would have been by giving up at
  once; if not, nothing is lost.
- **The process dies in the middle.** The same: the next use presents the stored
  token, and the provider alone knows whether it still counts.

So a token may be presented more than once, but only while no answer to it has
arrived. After an answer it is never presented again.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass, field
from typing import Any, Protocol
from weakref import WeakValueDictionary

from app.auth.sealed import SealedRow, SealError

# The whole request to the provider, and storing its answer; whoever waits for the lock
# waits longer than both together, and is then told to try later.
PROVIDER_S = 12.0
STORE_S = 8.0
WAIT_S = 25.0
# Waits before each further try to end a session nobody uses any more: a day in all.
END_AGAIN_S = (5.0, 30.0, 60.0, 300.0, 900.0, *(3600.0,) * 23)

log = logging.getLogger(__name__)


class GrantMissingError(PermissionError):
    def __init__(
        self, message: str, code: str = "ASSIST-GRANT-MISSING", *, detail: str = ""
    ) -> None:
        super().__init__(message)
        # detail: the code shown with an approval request, for the person only, or why
        # the provider ended no session
        self.code, self.detail = code, detail


class GrantEndedError(GrantMissingError):
    """The provider refused the token of the grant, or the grant was lost in a renewal."""


@dataclass(frozen=True)
class Renewed:
    """An access token of the gate and the offline token that takes the place of the old one."""

    access: str = field(repr=False)
    offline: str | None = field(repr=False)  # None: the provider keeps the old one valid


class Renewer(Protocol):
    async def renew(self, offline: str) -> Renewed: ...

    async def end(self, offline: str) -> str | None:
        """End the session of the token. None: done; else why it may still live."""
        ...


class Locks:
    """One lock per key for the tasks of this process, kept while somebody holds it."""

    def __init__(self) -> None:
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    @asynccontextmanager
    async def held(self, key: str) -> AsyncIterator[None]:
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            yield


def session_of(token: str) -> str | None:
    """The provider's session (`sid`) an offline token belongs to; None if it names none.

    Grants a person gives in one browser session share one offline session at the
    provider, and ending any of their tokens ends all of them. Only read to decide
    whether to end one: the token came from the provider itself.
    """
    try:
        body = token.split(".")[1]
        sid = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["sid"]
    except (IndexError, ValueError, KeyError, TypeError):
        return None
    return sid if isinstance(sid, str) and sid else None


async def uninterrupted[T](work: Coroutine[Any, Any, T]) -> T:
    """Finish `work` even if the request that asked for it is cancelled."""
    return await asyncio.shield(asyncio.ensure_future(work))


DELEGATION, REGISTRY_GRANT = "delegation", "grant"


@dataclass(frozen=True)
class Held:
    """One sealed offline token of a person, whichever table it lies in."""

    table: str  # DELEGATION or REGISTRY_GRANT
    id: str
    person: str
    binding: str  # what the seal binds besides id and person
    sealed: SealedRow = field(repr=False)
    running: bool = True  # neither run out nor withdrawn


class HeldRows(Protocol):
    """The person's tokens of both tables, under the one lock of the person."""

    async def standing(self, person: str) -> list[Held]:
        """Every sealed token of the person, those that no longer run too."""
        ...

    async def drop(self, held: Held, *, lost: bool) -> None:
        """Remove the token and end its grant. `lost`: not by the person."""
        ...

    async def renewed(self, grant_id: str, sealed: SealedRow) -> bool:
        """The next token in the place of this one; False: the grant is gone."""
        ...


class HeldStore(Protocol):
    def locked(
        self, person: str, *, renewal: bool = False
    ) -> AbstractAsyncContextManager[HeldRows]: ...


class Sealer(Protocol):
    def seal(self, *, grant_id: str, person: str, target: str, secret: bytes) -> Any: ...

    def open(self, row: SealedRow, *, grant_id: str, person: str, target: str) -> Any: ...


async def _maybe(value: Any) -> Any:
    """The key file seals in place; Transit seals over the network."""
    return await value if inspect.isawaitable(value) else value


class GrantSessions:
    """Renews, loses and ends the persons' tokens; both kinds of grant go through here.

    Grants given in one browser session share a session at the provider. It is ended
    with the last running grant that uses it, of either kind; until then a withdrawn
    one only loses its token here, so nobody holds it any more. Where that cannot be
    told (no `sid`, nothing readable) the session is ended, except in the place of a
    grant given just now, which that could end as well.
    """

    def __init__(
        self, sealed: Sealer, provider: Renewer, lost: Callable[[Held], None] | None = None
    ) -> None:
        self.sealed, self.provider = sealed, provider
        self.lost = lost  # told of every grant that ended without the person
        self._ending: set[asyncio.Task[None]] = set()

    async def _lose(self, rows: HeldRows, held: Held) -> None:
        await rows.drop(held, lost=True)
        if self.lost is not None:
            self.lost(held)

    async def seal(self, grant_id: str, person: str, binding: str, token: str) -> SealedRow:
        row: SealedRow = await _maybe(
            self.sealed.seal(
                grant_id=grant_id, person=person, target=binding, secret=token.encode()
            )
        )
        return row

    async def open(self, held: Held) -> str | None:
        """The token; None: the row was changed, or sealed under another key."""
        try:
            opened = self.sealed.open(
                held.sealed, grant_id=held.id, person=held.person, target=held.binding
            )
            return bytes(await _maybe(opened)).decode()
        except SealError:
            return None

    async def _sharing(self, rows: HeldRows, person: str, session: str) -> list[Held]:
        """The person's running grants in this session of the provider."""
        out = []
        for held in await rows.standing(person):
            token = await self.open(held) if held.running else None
            if token is not None and session_of(token) == session:
                out.append(held)
        return out

    async def last(
        self, rows: HeldRows, person: str, token: str, *, but: str = "", for_new: bool = False
    ) -> bool:
        """Whether the session of `token` is to be ended: no running grant uses it.

        `but`: a grant that does not count. `for_new`: a grant given just now takes the
        place of this one, so a session that cannot be told is left to run out.
        """
        session = session_of(token)
        if session is not None:
            try:
                return all(h.id == but for h in await self._sharing(rows, person, session))
            except Exception as exc:  # noqa: BLE001 - whatever keeps the rows unread
                log.warning("grants of a session not readable (%s)", type(exc).__name__)
        if for_new:
            log.warning("the session of a replaced grant is left to run out")
        return not for_new

    async def discard(self, store: HeldStore, person: str, token: str) -> None:
        """A token that was never stored: end its session, unless a running grant uses it."""
        last = True
        with suppress(Exception):  # not readable: end it
            async with store.locked(person) as rows:
                last = await self.last(rows, person, token)
        if last:
            await self.finish(store, person, token)

    async def finish(self, store: HeldStore, person: str, token: str) -> None:
        """End a session whose last grant is gone; if the provider does not, try again.

        The grant itself ended before, whatever becomes of this. The token waits in the
        memory of this process alone, for at most a day (`END_AGAIN_S`): after a restart
        nobody holds it, and the session runs out at the provider.
        """
        if await self.provider.end(token) is not None:
            task = asyncio.create_task(self._finish_later(store, person, token))
            self._ending.add(task)
            task.add_done_callback(self._ending.discard)

    async def _finish_later(self, store: HeldStore, person: str, token: str) -> None:
        session = session_of(token)
        for wait in END_AGAIN_S:
            await asyncio.sleep(wait)
            try:
                if session is not None:
                    async with store.locked(person) as rows:
                        if await self._sharing(rows, person, session):
                            return  # given again in the same session: it ends with that one
            except Exception as exc:  # noqa: BLE001 - unread rows end no session
                log.warning("grants of a session not readable (%s)", type(exc).__name__)
                continue
            if await self.provider.end(token) is None:
                log.info("a session was ended on a later try")
                return
        log.error("a session was not ended: it runs out at the identity provider")

    async def leave(self, store: HeldStore, person: str) -> None:
        """The person left: every session is ended at the provider, then every row goes.

        `ASSIST-GRANT-IDP`: the provider did not end one. The rows stay for the next try.
        """
        async with store.locked(person, renewal=True) as rows:
            standing = await rows.standing(person)
            ended: set[str] = set()
            for held in standing:
                token = await self.open(held)
                if token is None:
                    # Changed, or sealed under a key that is gone: nobody can end it here.
                    log.warning("grant %s does not open: its session runs out", held.id)
                    continue
                session = session_of(token)
                if session in ended:
                    continue
                if (why := await self.provider.end(token)) is not None:
                    raise GrantMissingError(
                        "a session was not ended", "ASSIST-GRANT-IDP", detail=why
                    )
                if session is not None:
                    ended.add(session)
            for held in standing:
                await rows.drop(held, lost=False)

    async def renew(self, rows: HeldRows, held: Held) -> str | None:
        """An access token of the gate from the grant, its next token stored first.

        The caller holds the lock of the person and read `held` under it. None: the
        token cannot be opened. Raises `GrantEndedError` when the grant is lost, and
        `GrantMissingError` (`ASSIST-GRANT-IDP`) when it stays for a later try.
        """
        token = await self.open(held)
        if token is None:
            return None
        try:
            async with asyncio.timeout(PROVIDER_S):
                new = await self.provider.renew(token)
        except TimeoutError:
            raise GrantMissingError("identity provider too slow", "ASSIST-GRANT-IDP") from None
        except GrantEndedError:
            await self._refused(rows, held, token)
            raise
        if new.offline is None:
            return new.access
        try:
            async with asyncio.timeout(STORE_S):
                kept = await rows.renewed(
                    held.id, await self.seal(held.id, held.person, held.binding, new.offline)
                )
        except Exception as exc:  # the database or the key service, whatever it raises
            # The class alone: the message of an error may quote what was to be stored.
            log.error("grant %s is lost: storing failed (%s)", held.id, type(exc).__name__)  # noqa: TRY400
            with suppress(Exception):  # otherwise the provider refuses the old token next time
                async with asyncio.timeout(STORE_S):
                    await self._lose(rows, held)
            await self._end_if_last(rows, held, new.offline)
            raise GrantEndedError("the renewed grant could not be stored") from None
        if not kept:  # erased meanwhile
            await self._end_if_last(rows, held, new.offline)
            raise GrantEndedError("the grant is gone")
        return new.access

    async def _end_if_last(self, rows: HeldRows, held: Held, token: str) -> None:
        last = True
        with suppress(TimeoutError):
            async with asyncio.timeout(STORE_S):
                last = await self.last(rows, held.person, token, but=held.id)
        if last:
            await self.provider.end(token)

    async def _refused(self, rows: HeldRows, held: Held, token: str) -> None:
        """The provider refused the token: its session is over, for every grant in it.

        Those are lost as well. They go now, so the person sees at once which grants
        are to be given again.
        """
        lost = [held]
        if (session := session_of(token)) is not None:
            lost += [h for h in await self._sharing(rows, held.person, session) if h.id != held.id]
        for h in lost:
            log.warning("grant %s is lost: the identity provider refused its session", h.id)
            await self._lose(rows, h)
