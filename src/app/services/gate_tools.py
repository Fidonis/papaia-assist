"""assist-gate towards the tool servers of the platform (ADR 0032, F-ASS-23, F-ASS-24).

The platform catalog names the servers (`app.core.catalog_tools`); a new
entry appears without a restart, a removed one is gone. The administration's
list is the catalog's description, never a call with its own token. The
organisation releases single tools,
for everyone or for persons it names (on their request or
not); a release holds the pin of what was released. A reading tool is
released only when the organisation confirms that it reads. A tool whose
catalog entry declares a write, a send, a delete or no known effect is never
called from the turn: the gate prepares a card with the target's current
title, read with the person's token through a released reading tool, and
calls it only when that same person confirms the card, once per card, with
an audit row (ADR 0055).
Every list and every call uses the person's own token for the audience of
that one server, exchanged from the grant the person gave (ADR 0027); no
token leaves the gate. Before a call the gate lists the tools again: a tool
that differs from its pin is not called.

A server with `context` gets the signed context of every request (ADR 0036):
the acting assistant and the room, for a group room with its members. Such a
server may state the class of each tool and answer; a server with
`group_answers` evaluates the room itself, and its answer may then go into
the room. A server with `drafts_url` prepares private drafts the person
confirmed in the conversation; nothing is created before the person opens the
link the server returns.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx
import jsonschema
from papaia_kit.catalog import canonical_json
from papaia_kit.correlation import new_correlation_id

from app.auth.assist_context import ContextError, ContextSigner, participants
from app.auth.audit import AuditLog
from app.auth.grants import MISSING
from app.auth.registry_grant import GrantMissingError, RegistryGrants
from app.auth.step_token import StepTokenError
from app.connectors.mcp_client import Extra, McpClient, ToolServerError
from app.core import usage
from app.core.content import DataClass
from app.core.platform_tools import (
    ALL,
    CHECK_ACCESS,
    PAGES,
    PERSON_ID,
    PERSONS,
    RESOURCE_PART,
    Operation,
    PlatformTool,
    RoomContext,
    Server,
    ToolError,
    meta_of,
    offerable,
    pin_of,
    reads_only_hint,
    strict,
    suite_class,
    text_of,
    tool_class,
)
from app.core.room_checks import Question, RoomCheckLimit
from app.core.usage import UsageCounter
from app.services.gate_rooms import DelegatedCheck, Holder, room_result

log = logging.getLogger("assist.tools")

CACHE_S = 60
RESULT_CHARS = 6000
KEEP_DAYS = 90
PER_DAY = 200
# Failures of the server itself, not refusals of a tool or of the gate.
SERVER_FAILED = frozenset({"ASSIST-TOOLS-UNREACHABLE", "ASSIST-TOOLS-PROTOCOL"})
# Resources in one `check_access` call at most (contract V-05).
CHECK_MAX = 100
REQUESTED, GRANTED = "requested", "granted"
DIRECT = RoomContext("direct")
DRAFT_TOOL = "drafts"
DRAFT_MAX_BYTES = 16_000
# A card waits at most ten minutes for the person (F-ASS-25).
CARD_S = 600
# Characters of a value or a title on a card at most.
CARD_TEXT = 200
CARD_VALUES = 10
# Cards one person may have waiting in the gate at once.
CARDS_PER_PERSON = 20


@dataclass
class _Card:
    """A writing call the person has not confirmed yet; it lives in the gate's process."""

    person: str
    server: str
    tool: str
    pin: str
    args: dict[str, Any]
    resource: tuple[str, str]  # kind and id of the target, empty when none
    assistant: str
    expires: float
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    result: dict[str, Any] | None = None


@dataclass(frozen=True)
class Release:
    pin: str
    scope: str  # ALL or PERSONS


class ToolStore(Protocol):
    async def releases(self) -> dict[tuple[str, str], Release]: ...

    async def release(self, server: str, tool: str, pin: str, scope: str, by: str) -> None: ...

    async def withdraw(self, server: str, tool: str, by: str) -> None: ...

    async def persons(self) -> dict[tuple[str, str, str], tuple[str, str]]:
        """(server, tool, person) -> (state, name of the person as they signed in)."""
        ...

    async def request(self, server: str, tool: str, person: str, name: str) -> None: ...

    async def settle(
        self, server: str, tool: str, person: str, by: str, *, grant: bool
    ) -> None: ...

    async def off(self, person: str) -> set[str]: ...

    async def switch(self, person: str, server: str, *, on: bool) -> None: ...

    async def used(self, person: str, day: str) -> int: ...

    async def count(self, person: str, day: str, server: str, tool: str, outcome: str) -> None: ...

    async def note(self, kind: str, by: str, server: str, tool: str, pin: str) -> None:
        """An entry of the governance chain, without content."""
        ...

    async def forget(self, person: str, by: str) -> None:
        """Requests, grants, switches and counts of one person go (a person left)."""
        ...

    async def purge(self, before: str) -> None:
        """Counts of days before `before` go."""
        ...


class MemoryToolStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], Release] = {}
        self.people: dict[tuple[str, str, str], tuple[str, str]] = {}
        self.offs: set[tuple[str, str]] = set()
        self.events: list[tuple[str, str, str]] = []
        self.called: list[dict[str, str]] = []

    async def releases(self) -> dict[tuple[str, str], Release]:
        return dict(self.rows)

    async def release(self, server: str, tool: str, pin: str, scope: str, by: str) -> None:
        self.rows[(server, tool)] = Release(pin, scope)
        self.events.append(("tool.released", by, f"{server}/{tool}"))

    async def withdraw(self, server: str, tool: str, by: str) -> None:
        if self.rows.pop((server, tool), None) is not None:
            self.people = {k: v for k, v in self.people.items() if k[:2] != (server, tool)}
            self.events.append(("tool.withdrawn", by, f"{server}/{tool}"))

    async def persons(self) -> dict[tuple[str, str, str], tuple[str, str]]:
        return dict(self.people)

    async def request(self, server: str, tool: str, person: str, name: str) -> None:
        self.people.setdefault((server, tool, person), (REQUESTED, name))

    async def settle(self, server: str, tool: str, person: str, by: str, *, grant: bool) -> None:
        key = (server, tool, person)
        if grant:
            # A person the administration names needs no request first.
            self.people[key] = (GRANTED, self.people.get(key, ("", person))[1])
            self.events.append(("tool.granted", by, f"{server}/{tool}:{person}"))
        elif self.people.pop(key, None) is not None:
            self.events.append(("tool.revoked", by, f"{server}/{tool}:{person}"))

    async def off(self, person: str) -> set[str]:
        return {s for p, s in self.offs if p == person}

    async def switch(self, person: str, server: str, *, on: bool) -> None:
        (self.offs.discard if on else self.offs.add)((person, server))

    async def used(self, person: str, day: str) -> int:
        return sum(1 for e in self.called if (e["person"], e["day"]) == (person, day))

    async def count(self, person: str, day: str, server: str, tool: str, outcome: str) -> None:
        self.called.append(
            {"person": person, "day": day, "server": server, "tool": tool, "outcome": outcome}
        )

    async def note(self, kind: str, by: str, server: str, tool: str, pin: str) -> None:
        self.events.append((kind, by, f"{server}/{tool}"))

    async def forget(self, person: str, by: str) -> None:
        self.people = {k: v for k, v in self.people.items() if k[2] != person}
        self.offs = {o for o in self.offs if o[0] != person}
        self.called = [c for c in self.called if c["person"] != person]
        self.events.append(("tool.person_removed", by, person))

    async def purge(self, before: str) -> None:
        self.called = [c for c in self.called if c["day"] >= before]


# The servers as they are now: the catalog's, read again by the kit's reader.
Directory = Callable[[], tuple[Server, ...]]


class ToolLink:
    def __init__(  # noqa: PLR0913 - the link and its limits
        self,
        servers: Directory,
        grants: RegistryGrants,
        store: ToolStore,
        *,
        http: Callable[[Server], httpx.AsyncClient],
        per_day: int = PER_DAY,
        clock: Callable[[], float] = time.time,
        signer: ContextSigner | None = None,
        audit: AuditLog | None = None,
        usage: UsageCounter | None = None,
        delegations: Holder | None = None,
        listed: Callable[[str], bool | None] | None = None,
        room_limit: RoomCheckLimit | None = None,
    ) -> None:
        if signer is None and any(s.context for s in servers()):
            raise ContextError("a server with context needs the gate's context key")
        self._directory, self._make_http = servers, http
        # Whether the catalog names an entry at all (`CatalogDirectory.listed`).
        self._listed = listed
        self.grants, self.store, self.per_day, self.clock = grants, store, per_day, clock
        self.signer, self.audit = signer, audit
        # Sums per catalog entry without the person for the administration (ADR 0056).
        self.usage = usage
        # The members' delegations for the rights check in group rooms (ADR 0054),
        # and the limit of those checks per room and minute (ASS-22-A11). Without
        # the limit no member is checked: a group room gets public content only.
        self.delegations, self.room_limit = delegations, room_limit
        self._links: dict[str, tuple[Server, httpx.AsyncClient, McpClient]] = {}
        self._cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self._reported: set[tuple[str, str, str]] = set()
        # Cards of writing calls by their id, which is also the idempotency key.
        self._cards: dict[str, _Card] = {}
        # Asked with "tool.read" and "tool.read:<server>" (FA-73); set by the service.
        self.stopped: Callable[[str], Awaitable[bool]] | None = None

    @property
    def servers(self) -> dict[str, Server]:
        """The servers now; a new or moved one gets its own connection and audience."""
        now = {s.name: s for s in self._directory()}
        for name, s in now.items():
            known = self._links.get(name)
            if known is None or (known[0].url, known[0].ca_file) != (s.url, s.ca_file):
                client = self._make_http(s)
                self._links[name] = (s, client, McpClient(client, s.url))
                self._cache = {k: v for k, v in self._cache.items() if k[1] != name}
            self.grants.allow(s.audience, s.scope)
        return now

    def names_entry(self, entry_id: str) -> bool | None:
        """Whether the catalog names the entry; None while no valid catalog is loaded.

        Without a catalog of its own the directory names exactly its servers.
        """
        if self._listed is not None:
            return self._listed(entry_id)
        return any(s.entry_id == entry_id for s in self._directory())

    def _client(self, server: str) -> McpClient:
        return self._links[server][2]

    def _audit(self, by: str, operation: str, effect: str, server: str) -> None:
        """One `papaia.audit/1` row per change, without content or token."""
        if self.audit is None:
            return
        spec = self._links.get(server)
        self.audit.operation(
            sub=by,
            operation=operation,
            effect=effect,
            catalog_id=(spec[0].entry_id or None) if spec is not None else None,
            correlation_id=new_correlation_id(),
        )

    def _extra(self, server: Server, token: str, assistant: str, room: RoomContext) -> Extra:
        """The signed context, made anew for every request (each `jti` counts once)."""
        signer = self.signer
        if server.context and signer is None:
            raise ToolError("ASSIST-GATE-REQUEST")
        if not server.context or signer is None:
            return None
        # The claims the gate checked when it got the token; never read from it unchecked.
        try:
            claims = self.grants.claims(token)
        except GrantMissingError:
            raise ToolError("ASSIST-GATE-REQUEST") from None

        def make() -> Mapping[str, str]:
            try:
                return signer.headers(
                    audience=server.audience,
                    bearer=token,
                    claims=claims,
                    assistant=assistant,
                    room=room,
                )
            except ContextError:
                raise ToolError("ASSIST-GATE-REQUEST") from None

        return make

    @staticmethod
    def _pin(server: Server, tool: Mapping[str, Any]) -> str:
        return pin_of(tool, contract=server.context)

    async def _tools(
        self,
        person: str,
        server: Server,
        *,
        fresh: bool,
        assistant: str = PAGES,
        room: RoomContext = DIRECT,
    ) -> list[dict[str, Any]]:
        key = (person, server.name)
        hit = self._cache.get(key)
        group = room.kind != "direct"
        if not fresh and not group and hit is not None and hit[0] > self.clock():
            return hit[1]
        token = await self.grants.token(person, server.audience)
        extra = self._extra(server, token, assistant, room)
        tools = await self._client(server.name).list_tools(token, extra)
        if not group:
            # A room's list is not the person's list: only the direct one is kept.
            self._cache[key] = (self.clock() + CACHE_S, tools)
        return tools

    async def _changed(self, by: str, server: str, tool: str, pin: str) -> None:
        if (server, tool, pin) not in self._reported:
            self._reported.add((server, tool, pin))
            await self.store.note("tool.changed", by, server, tool, pin)

    def _usable(
        self,
        key: tuple[str, str],
        release: Release,
        person: str,
        people: dict[tuple[str, str, str], tuple[str, str]],
    ) -> bool:
        if release.scope == ALL:
            return True
        return people.get((*key, person), ("", ""))[0] == GRANTED

    # -- the organisation -------------------------------------------------------

    @staticmethod
    def _who(
        people: dict[tuple[str, str, str], tuple[str, str]], server: str, tool: str
    ) -> dict[str, list[dict[str, str]]]:
        known = {p: v for (s, tl, p), v in people.items() if (s, tl) == (server, tool)}
        return {
            kind: [
                {"person": p, "name": n} for p, (state, n) in sorted(known.items()) if state == st
            ]
            for kind, st in (("requests", REQUESTED), ("granted", GRANTED))
        }

    def _described(
        self,
        server: Server,
        releases: dict[tuple[str, str], Release],
        people: dict[tuple[str, str, str], tuple[str, str]],
    ) -> list[dict[str, Any]]:
        """The tools of a catalog server as its entry describes them; the server is not asked."""
        out = []
        for op in server.operations:
            rel = releases.get((server.name, op.name))
            same = rel is not None and rel.pin == op.pin
            out.append(
                {
                    "tool": op.name,
                    "title": op.titles["de"][:80],
                    "titles": dict(op.titles),
                    "description": "",
                    "effect": op.effect,
                    "data_class": op.data_class.name.lower(),
                    "scope": rel.scope if rel is not None and same else "",
                    "changed": rel is not None and not same,
                    "offerable": op.usable,
                    "reads_hint": op.reads,
                    "writes": op.writes,
                    **self._who(people, server.name, op.name),
                }
            )
        return out

    async def listed(self, person: str) -> list[dict[str, Any]]:
        """Every server with every tool and its state, as the administrator sees it."""
        releases, people = await self.store.releases(), await self.store.persons()
        out = []
        for server in self.servers.values():
            entry: dict[str, Any] = {
                "server": server.name,
                "title": server.title,
                "titles": dict(server.titles),
                "data_class": server.data_class.name.lower(),
                "error": "",
                "tools": [],
            }
            if server.from_catalog:
                if not server.running:
                    entry["error"] = "ASSIST-TOOLS-UNREACHABLE"
                entry["tools"] = self._described(server, releases, people)
                out.append(entry)
                continue
            try:
                tools = await self._tools(person, server, fresh=True)
            except ToolError as exc:
                entry["error"], tools = exc.code, []
            for t in tools:
                name = str(t.get("name"))
                rel = releases.get((server.name, name))
                same = rel is not None and rel.pin == self._pin(server, t)
                entry["tools"].append(
                    {
                        "tool": name,
                        "title": str(t.get("title") or name)[:80],
                        "description": str(t.get("description") or "")[:1000],
                        "scope": rel.scope if rel is not None and same else "",
                        "changed": rel is not None and not same,
                        "offerable": offerable(t),
                        "reads_hint": reads_only_hint(t),
                        **self._who(people, server.name, name),
                    }
                )
            out.append(entry)
        return out

    async def _release_pin(self, person: str, spec: Server, tool: str, *, reads_only: bool) -> str:
        if spec.from_catalog:
            op = spec.operation(tool)
            if op is None:
                raise ToolError("ASSIST-TOOLS-UNKNOWN")
            # A reading tool needs the administration's confirmation that it reads;
            # a writing one is called only behind a card (ADR 0055), never `check`.
            if op.effect == "check" or (op.reads and not reads_only):
                raise ToolError("ASSIST-TOOLS-WRITE")
            if not op.offerable:
                raise ToolError("ASSIST-TOOLS-UNKNOWN")
            return op.pin
        if not reads_only:
            raise ToolError("ASSIST-TOOLS-WRITE")
        tools = await self._tools(person, spec, fresh=True)
        found = next((t for t in tools if t.get("name") == tool), None)
        if found is None or not offerable(found):
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        return self._pin(spec, found)

    async def release(
        self, person: str, server: str, tool: str, *, scope: str, reads_only: bool
    ) -> None:
        self._cache.clear()
        if not scope:
            await self.store.withdraw(server, tool, person)
            self._audit(person, "tool_withdraw", "delete", server)
            return
        spec = self.servers.get(server)
        if scope not in (ALL, PERSONS) or spec is None:
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        pin = await self._release_pin(person, spec, tool, reads_only=reads_only)
        await self.store.release(server, tool, pin, scope, person)
        self._audit(person, "tool_release", "write", server)

    async def settle(self, admin: str, server: str, tool: str, person: str, *, grant: bool) -> None:
        """Allow a person, asked for or named by the administration, or take it back."""
        rel = (await self.store.releases()).get((server, tool))
        if grant and (rel is None or rel.scope != PERSONS or not PERSON_ID.fullmatch(person)):
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        await self.store.settle(server, tool, person, admin, grant=grant)
        self._audit(
            admin, "tool_grant" if grant else "tool_revoke", "write" if grant else "delete", server
        )

    # -- the person ---------------------------------------------------------------

    def _state(
        self,
        key: tuple[str, str],
        rel: Release,
        person: str,
        people: dict[tuple[str, str, str], tuple[str, str]],
    ) -> str:
        if self._usable(key, rel, person, people):
            return "on"
        return REQUESTED if (*key, person) in people else "request"

    async def mine(self, person: str) -> list[dict[str, Any]]:
        """What the organisation released, as this person finds it on each server."""
        releases, people = await self.store.releases(), await self.store.persons()
        off = await self.store.off(person)
        out = []
        for server in self.servers.values():
            mine = {k: r for k, r in releases.items() if k[0] == server.name}
            if not mine:
                continue
            entry: dict[str, Any] = {
                "server": server.name,
                "title": server.title,
                "titles": dict(server.titles),
                "off": server.name in off,
                "error": "",
                "tools": [],
            }
            if server.from_catalog:
                if not server.running:
                    entry["error"] = "ASSIST-TOOLS-UNREACHABLE"
                for op in server.operations:
                    key = (server.name, op.name)
                    rel = mine.get(key)
                    if rel is None or rel.pin != op.pin or not op.usable:
                        continue
                    entry["tools"].append(
                        {
                            "tool": op.name,
                            "title": op.titles["de"][:80],
                            "titles": dict(op.titles),
                            "description": "",
                            "writes": op.writes,
                            "state": self._state(key, rel, person, people),
                        }
                    )
                out.append(entry)
                continue
            try:
                tools = await self._tools(person, server, fresh=False)
            except ToolError as exc:
                entry["error"], tools = exc.code, []
            for t in tools:
                key = (server.name, str(t.get("name")))
                rel = mine.get(key)
                if rel is None or rel.pin != self._pin(server, t) or not offerable(t):
                    continue
                entry["tools"].append(
                    {
                        "tool": key[1],
                        "title": str(t.get("title") or key[1])[:80],
                        "description": str(t.get("description") or ""),
                        "state": self._state(key, rel, person, people),
                    }
                )
            out.append(entry)
        return out

    async def request(self, person: str, name: str, server: str, tool: str) -> None:
        rel = (await self.store.releases()).get((server, tool))
        if rel is None or rel.scope != PERSONS:
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        await self.store.request(server, tool, person, name[:80])
        self._audit(person, "tool_request", "write", server)

    async def switch(self, person: str, server: str, *, on: bool) -> None:
        if server not in self.servers:
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        await self.store.switch(person, server, on=on)
        self._audit(person, "tool_switch", "write", server)

    async def forget(self, admin: str, person: str) -> None:
        """A person left: what the tables hold about them goes, and every session of theirs."""
        await self.store.forget(person, admin)
        self._cache = {k: v for k, v in self._cache.items() if k[0] != person}
        await self.grants.leave(person)
        self._audit(admin, "tool_person_remove", "delete", "")

    async def _halted(self, server: str, *, write: bool = False) -> bool:
        """An emergency stop for every tool or for this server; unreadable stops count as set.

        A writing call is also held by a stop of `tool.write` or `tool.write:<server>`.
        """
        if self.stopped is None:
            return False
        kinds = ("tool.read", "tool.write") if write else ("tool.read",)
        try:
            for kind in kinds:
                if await self.stopped(kind) or await self.stopped(f"{kind}:{server}"):
                    return True
        except Exception:  # noqa: BLE001 - whatever keeps the stops unread closes the way
            return True
        return False

    # -- the turn -----------------------------------------------------------------

    @staticmethod
    def _matches(op: Operation, live: Mapping[str, Any] | None) -> bool:
        """The server offers the tool with exactly the inputs its catalog entry names."""
        if live is None:
            return False
        try:
            return canonical_json(live.get("inputSchema")) == canonical_json(op.input_schema)
        except (TypeError, ValueError):
            return False

    async def _offered(
        self,
        person: str,
        server: Server,
        mine: dict[tuple[str, str], Release],
        tools: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """The released tools of a server; one that differs from its pin falls out."""
        out: list[dict[str, Any]] = []
        if server.from_catalog:
            live = {str(t.get("name")): t for t in tools}
            for op in server.operations:
                rel = mine.get((server.name, op.name))
                if rel is None or not op.usable:
                    continue
                if rel.pin != op.pin or not self._matches(op, live.get(op.name)):
                    await self._changed(person, server.name, op.name, op.pin)
                    continue
                out.append(_catalog_tool(server, op))
            return out
        for t in tools:
            key = (server.name, str(t.get("name")))
            rel = mine.get(key)
            if rel is None or not offerable(t):
                continue
            pin = self._pin(server, t)
            if rel.pin != pin:
                await self._changed(person, *key, pin)
                continue
            cls = tool_class(t, server)
            if cls > server.data_class:
                # Above what the installation allows for this server: not offered.
                continue
            out.append(
                PlatformTool(
                    server=server.name,
                    tool=key[1],
                    description=str(t["description"]),
                    schema=strict(t["inputSchema"]),
                    pin=rel.pin,
                    data_class=cls,
                ).to_json()
            )
        return out

    async def offers(self, person: str, assistant: str = PAGES) -> list[dict[str, Any]]:
        """The tools the person's assistant may use now.

        The released tools of a catalog server that gives no list now are named with
        the reason, so that a question that needs one is answered truthfully; the log
        names the server and the failure.
        """
        releases, people = await self.store.releases(), await self.store.persons()
        off = await self.store.off(person)
        out: list[dict[str, Any]] = []
        # The missing grant at a server outside the catalog: it offers nothing then;
        # reported only when no catalog tool can be marked instead (ASS-29-A5).
        missing: GrantMissingError | None = None
        for server in self.servers.values():
            mine = {
                k: r
                for k, r in releases.items()
                if k[0] == server.name and self._usable(k, r, person, people)
            }
            if not mine or not server.running or server.name in off:
                continue
            if await self._halted(server.name):
                continue
            try:
                tools = await self._tools(person, server, fresh=False, assistant=assistant)
            except GrantMissingError as exc:
                if exc.code != MISSING:
                    raise
                if not server.from_catalog:
                    missing = missing or exc
                    continue
                # No grant of the person: nothing is asked; the planner may name the
                # tool, so that she gets the card to grant it (ASS-29-A5).
                out.extend(self._named(server, mine, grant_missing=True))
                continue
            except ToolError as exc:
                self._lost(server, exc)
                out.extend(self._named(server, mine, unavailable=exc.code))
                continue
            except StepTokenError as exc:
                # A token that breaks the rules is never sent: this server offers nothing.
                self._lost(server, exc)
                continue
            out.extend(await self._offered(person, server, mine, tools))
        if missing is not None and not any(o.get("grant") == "missing" for o in out):
            raise missing
        return out

    @staticmethod
    def _lost(server: Server, exc: ToolError | StepTokenError) -> None:
        """One line for the operator: server, code and class of the failure, no content."""
        cause = getattr(exc, "cause", "") or type(exc).__name__
        log.warning("tool server %s cannot be used now: %s (%s)", server.name, exc.code, cause)

    def _failed_call(self, server: Server, exc: ToolError) -> None:
        """The same line for a call, when the server failed and not the tool refused."""
        if exc.cause or exc.code in SERVER_FAILED:
            self._lost(server, exc)

    @staticmethod
    def _named(
        server: Server,
        mine: dict[tuple[str, str], Release],
        *,
        grant_missing: bool = False,
        unavailable: str = "",
    ) -> list[dict[str, Any]]:
        """The released, unchanged tools of a catalog server, marked with what is missing."""
        out = []
        for op in server.operations:
            rel = mine.get((server.name, op.name))
            if rel is None or rel.pin != op.pin or not op.usable:
                continue
            tool = _catalog_tool(server, op, grant_missing=grant_missing, unavailable=unavailable)
            out.append(tool)
        return out

    async def call(  # noqa: PLR0913 - the call and where it is made
        self,
        person: str,
        server: str,
        tool: str,
        pin: str,
        args: object,
        *,
        assistant: str = PAGES,
        room: RoomContext = DIRECT,
        question: Question | None = None,
    ) -> dict[str, Any]:
        """A reading call with the person's token, in the question the core names.

        The read and every rights check of a group room carry the question's
        correlation id; without a question the gate makes one for this call.
        A group room's call needs its question: the room is what the limit
        per minute counts (ASS-22-A11, ASS-22-A13).
        """
        if room.kind == "group" and question is None:
            raise ToolError("ASSIST-GATE-REQUEST")
        cid = question.correlation_id if question is not None else new_correlation_id()
        spec, rel, day = await self._ready(person, server, tool, pin, write=False)
        try:
            # In a group room a catalog read without a declared procedure is not
            # called at all (ASS-22-A8); servers that answer for the group decide themselves.
            group_op = (
                spec.operation(tool) if spec.from_catalog and not spec.group_answers else None
            )
            await room_result(None, room, group_op, None)
            found, result, listed = await self._call(
                person, spec, tool, rel, args, assistant=assistant, room=room, correlation_id=cid
            )
            out = self._result(spec, found, result, room, listed=listed)
            check, budget = self._room_check(spec, cid, question)
            shared = await room_result(result, room, group_op, check, budget=budget)
            if shared is not None:
                out |= {
                    "text": shared.text,
                    "room_safe": shared.room_safe,
                    "withheld": shared.withheld,
                    "procedure": shared.procedure,
                    # Counts only, for the core's audit row of the question.
                    "checks": {"calls": shared.checked, "limited": shared.limited},
                }
        except ToolError as exc:
            self._failed_call(spec, exc)
            await self.store.count(person, day, server, tool, exc.code)
            raise
        await self.store.count(person, day, server, tool, "ok")
        await usage.count(self.usage, self.clock(), usage.TOOL_CALLS, f"{server}/{tool}", person)
        return out

    async def _ready(
        self, person: str, server: str, tool: str, pin: str, *, write: bool
    ) -> tuple[Server, Release, str]:
        """Release, pin, stops, the person's own release and the day's limit, for a call now.

        A writing tool is refused on the way of a reading call: it needs a card.
        """
        key = (server, tool)
        rel = (await self.store.releases()).get(key)
        spec = self.servers.get(server)
        if rel is None or spec is None:
            raise ToolError("ASSIST-TOOLS-NOT-RELEASED")
        if rel.pin != pin:
            raise ToolError("ASSIST-TOOLS-CHANGED")
        if spec.from_catalog:
            op = spec.operation(tool)
            if op is None or op.pin != rel.pin or not op.usable:
                raise ToolError("ASSIST-TOOLS-CHANGED")
            if op.writes and not write:
                # No write without the person's confirmation (ASS-30).
                raise ToolError("ASSIST-TOOLS-CONFIRM")
            if write and not op.writes:
                raise ToolError("ASSIST-TOOLS-CHANGED")
            if not spec.running:
                raise ToolError("ASSIST-TOOLS-UNREACHABLE")
        elif write:
            # A server outside the catalog declares no effect: it only reads.
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        # The core asks the stops too; the gate does not rely on it.
        if await self._halted(server, write=write):
            raise ToolError("ASSIST-GATE-STOPPED")
        usable = self._usable(key, rel, person, await self.store.persons())
        if not usable or server in await self.store.off(person):
            raise ToolError("ASSIST-TOOLS-NOT-RELEASED")
        day = time.strftime("%Y-%m-%d", time.gmtime(self.clock()))
        # Counts serve the day's limit and the person's own insight, not a history.
        await self.store.purge(
            time.strftime("%Y-%m-%d", time.gmtime(self.clock() - KEEP_DAYS * 86400))
        )
        if await self.store.used(person, day) >= self.per_day:
            raise ToolError("ASSIST-TOOLS-LIMIT")
        return spec, rel, day

    # -- writing behind a card (ADR 0055) -------------------------------------------

    async def prepare(  # noqa: PLR0913 - the call and where it is made
        self,
        person: str,
        server: str,
        tool: str,
        pin: str,
        args: object,
        *,
        assistant: str = PAGES,
    ) -> dict[str, Any]:
        """A card for a writing call: action, server, the target's current title and the values.

        Nothing is written. The title is read with the person's own token
        through a reading operation of the same server for the same kind of
        resource that is released for this person; the card keeps the checked
        arguments, so a confirmation calls exactly what the person saw.
        """
        spec, _, _ = await self._ready(person, server, tool, pin, write=True)
        op = spec.operation(tool)
        assert op is not None  # noqa: S101 - checked by _ready
        tools = await self._tools(person, spec, fresh=True, assistant=assistant)
        try:
            schema = self._schema(
                spec, tool, next((t for t in tools if t.get("name") == tool), None)
            )
        except ToolError:
            await self._changed(person, server, tool, op.pin)
            raise
        try:
            jsonschema.validate(args, schema)
        except jsonschema.ValidationError:
            raise ToolError("ASSIST-TOOL-ARGUMENTS") from None
        assert isinstance(args, dict)  # noqa: S101 - the schema is of type object
        kind, id_field = op.resource
        rid = _target_id(args.get(id_field)) if kind else ""
        if kind and not rid:
            raise ToolError("ASSIST-TOOL-TARGET")
        title = (
            await self._title(person, spec, op, rid, tools=tools, assistant=assistant)
            if rid
            else ""
        )
        now = self.clock()
        self._cards = {k: c for k, c in self._cards.items() if c.expires > now}
        if sum(1 for c in self._cards.values() if c.person == person) >= CARDS_PER_PERSON:
            raise ToolError("ASSIST-TOOLS-CARDS")
        card = secrets.token_urlsafe(24)
        self._cards[card] = _Card(
            person, server, tool, pin, dict(args), (kind, rid), assistant, now + CARD_S
        )
        return {
            "card": card,
            "effect": op.effect,
            "action": dict(op.titles),
            "server": dict(spec.titles),
            "target": {"type": kind, "id": rid, "title": title} if rid else None,
            "values": _values(op.input_schema, args, skip=id_field),
            "expires_in": CARD_S,
        }

    async def _title(
        self,
        person: str,
        spec: Server,
        op: Operation,
        rid: str,
        *,
        tools: list[dict[str, Any]],
        assistant: str,
    ) -> str:
        """The target's current title in the target system; empty when no released tool reads it.

        Only a reading operation the organisation released for this person,
        with its pin and the server's live inputs unchanged, is called: the
        same checks as for an offer (ADR 0032). Without one the card names the
        target by its id.
        """
        releases, people = await self.store.releases(), await self.store.persons()
        live = {str(t.get("name")): t for t in tools}
        asked = {op.resource[1]: rid}
        for reader in spec.operations:
            rel = releases.get((spec.name, reader.name))
            if (
                not reader.reads
                or not reader.usable
                or reader.resource != op.resource
                or rel is None
                or rel.pin != reader.pin
                or not self._usable((spec.name, reader.name), rel, person, people)
                or not self._matches(reader, live.get(reader.name))
                or not jsonschema.Draft202012Validator(strict(reader.input_schema)).is_valid(asked)
            ):
                continue
            token = await self.grants.token(person, spec.audience)
            extra = self._extra(spec, token, assistant, DIRECT)
            result = await self._client(spec.name).call_tool(token, reader.name, asked, extra)
            shaped = result.get("structuredContent")
            for key in ("title", "name"):
                value = shaped.get(key) if isinstance(shaped, Mapping) else None
                if isinstance(value, str) and value.strip():
                    return _plain(value)
            return ""
        return ""

    async def confirm(self, person: str, card_id: str) -> dict[str, Any]:
        """Carry out the card's call once: the same id never calls a second time (ASS-30-A7).

        Only the person the card was made for confirms it; an unknown, expired
        or foreign card is refused alike, so nobody learns of another's card.
        """
        now = self.clock()
        self._cards = {k: c for k, c in self._cards.items() if c.expires > now}
        card = self._cards.get(card_id)
        if card is None or card.person != person:
            raise ToolError("ASSIST-TOOLS-CARD")
        async with card.lock:
            if card.result is not None:
                return {**card.result, "repeated": True}
            card.result = await self._execute(card_id, card)
            return dict(card.result)

    async def _execute(self, card_id: str, card: _Card) -> dict[str, Any]:
        cid = new_correlation_id()
        spec = self.servers.get(card.server)
        op = spec.operation(card.tool) if spec is not None else None
        effect = op.effect if op is not None and op.writes else "write"
        try:
            spec, _, day = await self._ready(
                card.person, card.server, card.tool, card.pin, write=True
            )
            op = spec.operation(card.tool)
            # Listed again at the confirmation: a tool that changed while the card
            # waited is not called with the held arguments (AR-05).
            tools = await self._tools(card.person, spec, fresh=True, assistant=card.assistant)
            if op is None or not self._matches(
                op, next((t for t in tools if t.get("name") == card.tool), None)
            ):
                await self._changed(card.person, card.server, card.tool, card.pin)
                raise ToolError("ASSIST-TOOLS-CHANGED")
            token = await self.grants.token(card.person, spec.audience)
        except (ToolError, GrantMissingError) as exc:
            # Nothing was called: a stop, a withdrawn release or grant, a changed
            # tool or the limit ends the card, with its row.
            if spec is not None and isinstance(exc, ToolError):
                self._failed_call(spec, exc)
            self._write_audit(card, cid, effect, spec, exc.code)
            return {"outcome": "refused", "code": exc.code, "correlation_id": cid}
        except Exception:  # noqa: BLE001 - a broken store or listing still ends the card
            self._write_audit(card, cid, effect, spec, "ASSIST-TOOLS-FAILED")
            return {"outcome": "refused", "code": "ASSIST-TOOLS-FAILED", "correlation_id": cid}
        extra = self._extra(spec, token, card.assistant, DIRECT)
        code = ""
        try:
            await self._client(spec.name).call_tool(
                token, card.tool, card.args, extra, correlation_id=cid, idempotency_key=card_id
            )
        except ToolError as exc:
            code = exc.code
            self._failed_call(spec, exc)
        except Exception:  # noqa: BLE001 - whatever ends the call, the card keeps its outcome
            code = "ASSIST-TOOLS-FAILED"
        await self.store.count(card.person, day, card.server, card.tool, code or "ok")
        self._write_audit(card, cid, effect, spec, code or None)
        if code:
            return {"outcome": "refused", "code": code, "correlation_id": cid}
        return {"outcome": "done", "code": "", "correlation_id": cid}

    def _write_audit(
        self, card: _Card, cid: str, effect: str, spec: Server | None, refused: str | None
    ) -> None:
        """One `papaia.audit/1` row per confirmed card: who, what, which target, never a value."""
        if self.audit is None:
            return
        kind, rid = card.resource
        self.audit.tool_write(
            sub=card.person,
            correlation_id=cid,
            catalog_id=(spec.entry_id or None) if spec is not None else None,
            aud=spec.audience if spec is not None else None,
            operation=card.tool,
            effect=effect,
            object_ref={"type": kind, "id": rid} if rid else None,
            refused=refused,
        )

    def _room_check(
        self, spec: Server, cid: str, question: Question | None
    ) -> tuple[DelegatedCheck | None, Callable[[int], Awaitable[bool]] | None]:
        """`check_access` per member with the member's own delegation, and the room's limit.

        Without the delegations, the limit or the question's room no member is
        checked: the room gets public content only (procedure 3).
        """
        limit = self.room_limit
        if self.delegations is None or limit is None or question is None:
            return None, None
        room = question.room

        async def budget(calls: int) -> bool:
            return await limit.take(room, calls)

        check = DelegatedCheck(
            self.delegations,
            self.grants.exchange,
            self._client(spec.name),
            audience=spec.audience,
            scope=spec.scope,
            correlation_id=cid,
        )
        return check, budget

    def _result(
        self,
        spec: Server,
        found: Mapping[str, Any],
        result: Mapping[str, Any],
        room: RoomContext,
        *,
        listed: bool,
    ) -> dict[str, Any]:
        """Text, class and, for a group room, whether the answer may go into the room."""
        text, cut = text_of(result, RESULT_CHARS)
        op = spec.operation(str(found.get("name")))
        cls = op.data_class if op is not None else tool_class(found, spec)
        if spec.context and "papaia/data_class" in meta_of(result):
            # What the server says of the actual answer counts, never less than announced.
            cls = max(cls, suite_class(meta_of(result)["papaia/data_class"]))
        if cls > spec.data_class:
            raise ToolError("ASSIST-TOOLS-CLASS")
        shaped = result.get("structuredContent")
        shaped = shaped if isinstance(shaped, Mapping) else {}
        grouped = spec.group_answers and room.kind == "group" and shaped.get("room") == "group"
        # Evaluated for every member (a signed list), or public for any newcomer.
        room_safe = grouped and (listed or cls is DataClass.PUBLIC)
        abstracted = room_safe and shaped.get("abstracted") is True
        link = str(shaped.get("link") or "") if abstracted else ""
        if link and _origin(link) != _origin(spec.url):
            link = ""
        return {
            "text": text,
            "truncated": cut,
            "data_class": cls.name.lower(),
            "room_safe": room_safe,
            "abstracted": abstracted,
            "link": link,
        }

    def _schema(self, spec: Server, tool: str, found: Mapping[str, Any] | None) -> dict[str, Any]:
        """The inputs as released: the catalog's for its servers, else the pinned listing's."""
        if spec.from_catalog:
            op = spec.operation(tool)
            if op is not None and self._matches(op, found):
                return strict(op.input_schema)
        elif found is not None and offerable(found):
            return strict(found["inputSchema"])
        raise ToolError("ASSIST-TOOLS-CHANGED")

    async def _call(  # noqa: PLR0913 - the call and where it is made
        self,
        person: str,
        spec: Server,
        tool: str,
        rel: Release,
        args: object,
        *,
        assistant: str,
        room: RoomContext,
        correlation_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        # Listed again with this call: what the server offers now is what is called.
        tools = await self._tools(person, spec, fresh=True, assistant=assistant, room=room)
        found = next((t for t in tools if t.get("name") == tool), None)
        if found is None and room.kind == "group":
            # The server does not offer it in this room: nothing changed.
            raise ToolError("ASSIST-TOOLS-ROOM")
        try:
            schema = self._schema(spec, tool, found)
            if not spec.from_catalog and self._pin(spec, found or {}) != rel.pin:
                raise ToolError("ASSIST-TOOLS-CHANGED")
        except ToolError:
            op = spec.operation(tool)
            pin = op.pin if op is not None else self._pin(spec, found or {})
            await self._changed(person, spec.name, tool, pin)
            raise
        assert found is not None  # noqa: S101 - a schema was found for it
        try:
            jsonschema.validate(args, schema)
        except jsonschema.ValidationError:
            raise ToolError("ASSIST-TOOL-ARGUMENTS") from None
        assert isinstance(args, dict)  # noqa: S101 - the schema is of type object
        token = await self.grants.token(person, spec.audience)
        extra = self._extra(spec, token, assistant, room)
        listed = room.kind == "group" and _listed(self.grants.claims(token), room)
        try:
            result = await self._client(spec.name).call_tool(
                token, tool, args, extra, correlation_id=correlation_id
            )
        except ToolServerError:
            self._cache.pop((person, spec.name), None)
            raise
        return found, result, listed

    # -- visibility of sources ----------------------------------------------------

    async def check(
        self, person: str, server: str, resources: list[tuple[str, str]], *, assistant: str = PAGES
    ) -> list[bool]:
        """Whether the person may read each resource now (`check_access`, ASS-07, ADR 0046).

        Ids go out, allowed or not comes back: no content, no title. The call
        uses the person's own token for that server; it needs no release, as
        it reads nothing, and counts against no limit. A server whose catalog
        entry names no `check_access` confirms nothing.
        """
        if not 1 <= len(resources) <= CHECK_MAX:
            raise ToolError("ASSIST-GATE-REQUEST")
        spec = self.servers.get(server)
        if spec is None or spec.check_access is None:
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        if not spec.running:
            raise ToolError("ASSIST-TOOLS-UNREACHABLE")
        if await self._halted(server):
            raise ToolError("ASSIST-GATE-STOPPED")
        asked = [{"type": kind, "id": rid} for kind, rid in resources]
        token = await self.grants.token(person, spec.audience)
        extra = self._extra(spec, token, assistant, DIRECT)
        result = await self._client(server).call_tool(
            token, CHECK_ACCESS, {"resources": asked, "right": "read"}, extra
        )
        return _allowed(result, asked)

    async def delegated(
        self, spec: Server, token: str, tool: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """A reading call with the person's token from her delegation (ADR 0047).

        The caller checked the operation against the catalog; the stops hold here too.
        """
        if await self._halted(spec.name):
            raise ToolError("ASSIST-GATE-STOPPED")
        if spec.name not in self.servers:
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        extra = self._extra(spec, token, PAGES, DIRECT)
        return await self._client(spec.name).call_tool(token, tool, args, extra)

    # -- drafts ---------------------------------------------------------------------

    async def draft(
        self, person: str, server: str, description: str, name: str, *, assistant: str
    ) -> dict[str, Any]:
        """A private draft the person confirmed; the server only prepares a link."""
        spec = self.servers.get(server)
        if spec is None or not spec.drafts_url:
            raise ToolError("ASSIST-TOOLS-UNKNOWN")
        if await self._halted(server) or await self._stop("app.draft"):
            raise ToolError("ASSIST-GATE-STOPPED")
        if server in await self.store.off(person):
            raise ToolError("ASSIST-TOOLS-NOT-RELEASED")
        day = time.strftime("%Y-%m-%d", time.gmtime(self.clock()))
        if await self.store.used(person, day) >= self.per_day:
            raise ToolError("ASSIST-TOOLS-LIMIT")
        token = await self.grants.token(person, spec.audience)
        extra = self._extra(spec, token, assistant, DIRECT)
        body: dict[str, Any] = {"description": description}
        if name:
            body["name"] = name
        headers = {"Authorization": f"Bearer {token}", **(extra() if extra else {})}
        try:
            r = await self._links[server][1].post(
                spec.drafts_url, json=body, headers=headers, follow_redirects=False
            )
        except httpx.HTTPError:
            await self.store.count(person, day, server, DRAFT_TOOL, "ASSIST-TOOLS-UNREACHABLE")
            raise ToolError("ASSIST-TOOLS-UNREACHABLE") from None
        try:
            out = _prepared(r, spec)
        except ToolError as exc:
            await self.store.count(person, day, server, DRAFT_TOOL, exc.code)
            raise
        await self.store.count(person, day, server, DRAFT_TOOL, "ok")
        await usage.count(
            self.usage, self.clock(), usage.TOOL_CALLS, f"{server}/{DRAFT_TOOL}", person
        )
        return out

    async def _stop(self, action: str) -> bool:
        if self.stopped is None:
            return False
        try:
            return await self.stopped(action)
        except Exception:  # noqa: BLE001 - unreadable stops count as set
            return True


def _catalog_tool(
    server: Server, op: Operation, *, grant_missing: bool = False, unavailable: str = ""
) -> dict[str, Any]:
    """A released tool of a catalog server as the turn gets it: the catalog's texts only."""
    return PlatformTool(
        server=server.name,
        tool=op.name,
        description=f"{op.titles['en']} ({server.titles.get('en', server.title)})",
        schema=strict(op.input_schema),
        pin=op.pin,
        data_class=op.data_class,
        resource_type=op.resource[0],
        resource_field=op.resource[1],
        effect=op.effect,
        titles=dict(op.titles),
        server_titles=dict(server.titles),
        grant_missing=grant_missing,
        unavailable=unavailable,
    ).to_json()


def _allowed(result: Mapping[str, Any], asked: list[dict[str, str]]) -> list[bool]:
    """The answers of `check_access`, exactly for what was asked and in that order."""
    shaped = result.get("structuredContent")
    exact = isinstance(shaped, Mapping) and set(shaped) == {"results"}
    rows = shaped.get("results") if exact and isinstance(shaped, Mapping) else None
    if not isinstance(rows, list) or len(rows) != len(asked):
        raise ToolError("ASSIST-TOOLS-PROTOCOL")
    out: list[bool] = []
    for row, want in zip(rows, asked, strict=True):
        if (
            not isinstance(row, Mapping)
            or set(row) != {"type", "id", "allowed"}
            or (row["type"], row["id"]) != (want["type"], want["id"])
            or not isinstance(row["allowed"], bool)
        ):
            raise ToolError("ASSIST-TOOLS-PROTOCOL")
        out.append(row["allowed"])
    return out


def _plain(value: str) -> str:
    """Text for a card: one line, printable, at most `CARD_TEXT` characters; never markup."""
    text = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    return text[:CARD_TEXT]


def _target_id(value: object) -> str:
    """The id of the call's target: a short printable id, never a number from a flag."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    rid = str(value)
    return rid if RESOURCE_PART.fullmatch(rid) else ""


def _values(
    schema: Mapping[str, Any], args: Mapping[str, Any], *, skip: str
) -> list[dict[str, str]]:
    """The arguments as the card shows them: the field's title from the catalog and the value."""
    props = schema.get("properties")
    props = props if isinstance(props, Mapping) else {}
    out = []
    for name, value in args.items():
        if name == skip or value in (None, "", [], {}):
            continue
        spec = props.get(name)
        title = spec.get("title") if isinstance(spec, Mapping) else None
        shown = (
            ", ".join(str(v) for v in value)
            if isinstance(value, list)
            else json.dumps(value, ensure_ascii=False)
            if isinstance(value, Mapping)
            else str(value)
        )
        label = title if isinstance(title, str) and title.strip() else name
        out.append({"name": _plain(label)[:80], "value": _plain(shown)})
    return out[:CARD_VALUES]


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.scheme.lower(), parts.netloc.lower()


def _listed(claims: Mapping[str, Any], room: RoomContext) -> bool:
    """Whether the context named every member of the room (the server evaluated them all)."""
    person_id = claims.get("person_id")
    found = participants(room, person_id if isinstance(person_id, str) else None)
    return found is not None and "person_ids" in found


_DRAFT_REFUSALS = {
    "qualification_required": "ASSIST-DRAFT-QUALIFICATION",
    "rate_limited": "ASSIST-TOOLS-BUSY",
    "builder_unavailable": "ASSIST-DRAFT-UNAVAILABLE",
}


def _prepared(r: httpx.Response, spec: Server) -> dict[str, Any]:
    """The answer of the drafts address, checked; only a link to the server itself is kept."""
    if len(r.content) > DRAFT_MAX_BYTES:
        raise ToolError("ASSIST-TOOLS-TOO-LARGE")
    try:
        data = r.json()
    except ValueError:
        data = None
    if r.status_code != httpx.codes.CREATED:
        code = data.get("code") if isinstance(data, dict) else None
        raise ToolError(_DRAFT_REFUSALS.get(str(code), "ASSIST-DRAFT-FAILED"))
    if not isinstance(data, dict) or data.get("status") != "prepared":
        raise ToolError("ASSIST-TOOLS-PROTOCOL")
    link = str(data.get("link") or "")
    if not link or _origin(link) != _origin(spec.url):
        raise ToolError("ASSIST-TOOLS-PROTOCOL")
    reasons = data.get("reasons")
    return {
        "name": str(data.get("name") or "")[:120],
        "link": link,
        "tier": str(data.get("tier") or "")[:20],
        "approver": str(data.get("approver") or "")[:120],
        "reasons": [str(x)[:200] for x in reasons[:5]] if isinstance(reasons, list) else [],
        "expires_at": str(data.get("expires_at") or "")[:40],
    }


class ToolCalls(Protocol):
    async def tool_offers(self, person: str, assistant: str = ...) -> list[dict[str, Any]]: ...

    async def tool_check(
        self, person: str, server: str, resources: list[tuple[str, str]], *, assistant: str = ...
    ) -> list[bool]: ...

    async def tool_call(  # noqa: PLR0913 - the call and where it is made
        self,
        person: str,
        server: str,
        tool: str,
        pin: str,
        args: object,
        *,
        assistant: str = ...,
        room: RoomContext | None = ...,
        question: Question | None = ...,
    ) -> dict[str, Any]: ...

    async def tool_prepare(  # noqa: PLR0913 - the call and where it is made
        self, person: str, server: str, tool: str, pin: str, args: object, *, assistant: str = ...
    ) -> dict[str, Any]: ...

    async def tool_confirm(self, person: str, card: str) -> dict[str, Any]: ...


class GateTools:
    """The turn's port: the person's released tools and their calls through the gate.

    It also answers the core's question whether the person may still see the
    sources of a memory entry (`check`, ADR 0046).
    """

    def __init__(self, gate: ToolCalls, person: str, *, assistant: str = PAGES) -> None:
        self.gate, self.person, self.assistant = gate, person, assistant

    async def offered(self) -> list[PlatformTool]:
        """Nothing is offered while the gate, the grant or a server is missing."""
        try:
            entries = await self.gate.tool_offers(self.person, self.assistant)
            return [PlatformTool.from_json(e) for e in entries]
        except (ToolError, GrantMissingError, KeyError, TypeError):
            return []

    async def call(
        self,
        tool: PlatformTool,
        args: dict[str, Any],
        room: RoomContext | None = None,
        *,
        question: Question | None = None,
    ) -> dict[str, Any]:
        return await self.gate.tool_call(
            self.person,
            tool.server,
            tool.tool,
            tool.pin,
            args,
            assistant=self.assistant,
            room=room,
            question=question,
        )

    async def prepare(self, tool: PlatformTool, args: dict[str, Any]) -> dict[str, Any]:
        """The card of a writing call (ADR 0055); nothing is written."""
        try:
            return await self.gate.tool_prepare(
                self.person, tool.server, tool.tool, tool.pin, args, assistant=self.assistant
            )
        except GrantMissingError as exc:
            raise ToolError(exc.code) from None

    async def confirm(self, card: str) -> dict[str, Any]:
        """The person confirmed the card: the gate calls once and answers with the outcome."""
        try:
            return await self.gate.tool_confirm(self.person, card)
        except GrantMissingError as exc:
            raise ToolError(exc.code) from None

    async def check(self, server: str, resources: list[tuple[str, str]]) -> list[bool]:
        try:
            return await self.gate.tool_check(
                self.person, server, resources, assistant=self.assistant
            )
        except GrantMissingError as exc:
            raise ToolError(exc.code) from None


class DraftCalls(Protocol):
    async def tool_draft(
        self, person: str, server: str, description: str, name: str, *, assistant: str
    ) -> dict[str, Any]: ...


class GateDrafts:
    """The draft lane's port: prepare a private draft through the gate (ADR 0036)."""

    def __init__(self, gate: DraftCalls, person: str, server: str, *, assistant: str) -> None:
        self.gate, self.person, self.server, self.assistant = gate, person, server, assistant

    async def prepare(self, description: str) -> dict[str, Any]:
        try:
            return await self.gate.tool_draft(
                self.person, self.server, description, "", assistant=self.assistant
            )
        except GrantMissingError as exc:
            raise ToolError(exc.code) from None
