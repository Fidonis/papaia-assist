"""Releases, requests and use of the platform's tool servers in assist-db (ADR 0032).

A tool server is named after its entry in the platform catalog; a release
holds the pin of the catalog's operation (F-ASS-23).

Belongs to assist-gate. A release, its withdrawal, a decision about a person
and a tool found changed enter the governance chain in the same transaction.
Calls are only counted per day: the chain holds no trace of single reads.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import asyncpg

from app.services.gate_tools import GRANTED, REQUESTED, Release


class DbToolStore:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def _run(
        self, sql: str, *args: Any, chain: tuple[str, str, str, dict[str, str]] | None = None
    ) -> Any:
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                out = await con.fetch(sql, *args)
                # Only what changed something is written to the chain.
                if chain is not None and out:
                    action, obj, actor, detail = chain
                    await con.execute(
                        "SELECT assist.gov_append($1, $2, $3, $4::jsonb)",
                        action,
                        obj,
                        actor,
                        json.dumps(detail),
                    )
                return out
        finally:
            await con.close()

    async def releases(self) -> dict[tuple[str, str], Release]:
        rows = await self._run("SELECT server, tool, pin, scope FROM assist.tool_releases")
        return {(r["server"], r["tool"]): Release(r["pin"], r["scope"]) for r in rows}

    async def release(self, server: str, tool: str, pin: str, scope: str, by: str) -> None:
        await self._run(
            "INSERT INTO assist.tool_releases (server, tool, pin, scope, released_by)"
            " VALUES ($1, $2, $3, $4, $5) ON CONFLICT (server, tool) DO UPDATE"
            " SET pin = $3, scope = $4, released_by = $5, released_at = now() RETURNING 1",
            server,
            tool,
            pin,
            scope,
            by,
            chain=("tool.released", f"{server}/{tool}", by, {"pin": pin, "scope": scope}),
        )

    async def withdraw(self, server: str, tool: str, by: str) -> None:
        await self._run(
            "DELETE FROM assist.tool_releases WHERE server = $1 AND tool = $2 RETURNING 1",
            server,
            tool,
            chain=("tool.withdrawn", f"{server}/{tool}", by, {}),
        )

    async def persons(self) -> dict[tuple[str, str, str], tuple[str, str]]:
        rows = await self._run("SELECT server, tool, person, state, name FROM assist.tool_persons")
        return {(r["server"], r["tool"], r["person"]): (r["state"], r["name"]) for r in rows}

    async def request(self, server: str, tool: str, person: str, name: str) -> None:
        await self._run(
            "INSERT INTO assist.tool_persons (server, tool, person, name, state)"
            " VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING",
            server,
            tool,
            person,
            name,
            REQUESTED,
        )

    async def settle(self, server: str, tool: str, person: str, by: str, *, grant: bool) -> None:
        obj = f"{server}/{tool}:{person}"
        if grant:
            # Asked for, or named by the administration without a request.
            await self._run(
                "INSERT INTO assist.tool_persons (server, tool, person, name, state, decided_by)"
                " VALUES ($1, $2, $3, $3, $5, $4) ON CONFLICT (server, tool, person)"
                " DO UPDATE SET state = $5, decided_by = $4, changed_at = now() RETURNING 1",
                server,
                tool,
                person,
                by,
                GRANTED,
                chain=("tool.granted", obj, by, {}),
            )
        else:
            await self._run(
                "DELETE FROM assist.tool_persons"
                " WHERE server = $1 AND tool = $2 AND person = $3 RETURNING 1",
                server,
                tool,
                person,
                chain=("tool.revoked", obj, by, {}),
            )

    async def off(self, person: str) -> set[str]:
        rows = await self._run("SELECT server FROM assist.tool_off WHERE person = $1", person)
        return {str(r["server"]) for r in rows}

    async def switch(self, person: str, server: str, *, on: bool) -> None:
        if on:
            await self._run(
                "DELETE FROM assist.tool_off WHERE person = $1 AND server = $2", person, server
            )
        else:
            await self._run(
                "INSERT INTO assist.tool_off (person, server) VALUES ($1, $2)"
                " ON CONFLICT DO NOTHING",
                person,
                server,
            )

    async def used(self, person: str, day: str) -> int:
        rows = await self._run(
            "SELECT coalesce(sum(calls), 0) AS n FROM assist.tool_usage"
            " WHERE person = $1 AND day = $2",
            person,
            dt.date.fromisoformat(day),
        )
        return int(rows[0]["n"])

    async def count(self, person: str, day: str, server: str, tool: str, outcome: str) -> None:
        await self._run(
            "INSERT INTO assist.tool_usage (person, day, server, tool, outcome, calls)"
            " VALUES ($1, $2, $3, $4, $5, 1)"
            " ON CONFLICT (person, day, server, tool, outcome)"
            " DO UPDATE SET calls = assist.tool_usage.calls + 1",
            person,
            dt.date.fromisoformat(day),
            server,
            tool,
            outcome,
        )

    async def note(self, kind: str, by: str, server: str, tool: str, pin: str) -> None:
        await self._run("SELECT 1", chain=(kind, f"{server}/{tool}", by, {"pin": pin}))

    async def forget(self, person: str, by: str) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute("DELETE FROM assist.tool_persons WHERE person = $1", person)
                await con.execute("DELETE FROM assist.tool_off WHERE person = $1", person)
                await con.execute("DELETE FROM assist.tool_usage WHERE person = $1", person)
                await con.execute(
                    "SELECT assist.gov_append('tool.person_removed', $1, $2, '{}'::jsonb)",
                    person,
                    by,
                )
        finally:
            await con.close()

    async def purge(self, before: str) -> None:
        await self._run(
            "DELETE FROM assist.tool_usage WHERE day < $1", dt.date.fromisoformat(before)
        )
