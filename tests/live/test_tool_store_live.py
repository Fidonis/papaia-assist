"""Releases, requests and use of the tool servers in assist-db (ADR 0032).

Needs the development database with the migrations applied (`make dev-up`).
"""

from __future__ import annotations

import asyncio
import uuid

import asyncpg
import pytest

from app.core.platform_tools import ALL, PERSONS
from app.db.tools import DbToolStore
from app.services.gate_tools import GRANTED, REQUESTED, Release

pytestmark = pytest.mark.live

GATE_DSN = "postgresql://assist_gate:dev-only-db@127.0.0.1:56432/assist"
CORE_DSN = "postgresql://assist_core:dev-only-db@127.0.0.1:56432/assist"
API_DSN = "postgresql://assist_api:dev-only-db@127.0.0.1:56432/assist"


async def _chain(obj: str) -> list[str]:
    api = await asyncpg.connect(API_DSN)
    try:
        rows = await api.fetch(
            "SELECT action FROM assist.governance WHERE object LIKE $1 ORDER BY seq", obj + "%"
        )
    finally:
        await api.close()
    return [str(r["action"]) for r in rows]


@pytest.mark.req("SE-21", "SE-52")
def test_release_request_decision_and_withdrawal_are_kept_and_enter_the_chain() -> None:
    server, person = f"s{uuid.uuid4().hex[:8]}", f"p-{uuid.uuid4().hex[:8]}"

    async def go() -> dict[str, object]:
        s = DbToolStore(GATE_DSN)
        out: dict[str, object] = {}
        await s.release(server, "search", "sha256:a", PERSONS, "erik")
        await s.release(server, "list", "sha256:b", ALL, "erik")
        out["released"] = {k: v for k, v in (await s.releases()).items() if k[0] == server}
        await s.request(server, "search", person, "Anna")
        await s.request(server, "search", person, "Anna")  # asked twice: one request
        fresh = DbToolStore(GATE_DSN)  # a new process sees the same
        out["asked"] = (await fresh.persons())[(server, "search", person)]
        await s.settle(server, "search", person, "erik", grant=True)
        out["granted"] = (await fresh.persons())[(server, "search", person)]
        await s.settle(server, "search", person, "erik", grant=False)
        out["revoked"] = (server, "search", person) not in await s.persons()
        await s.settle(server, "search", person, "erik", grant=False)  # nothing left: no entry
        await s.note("tool.changed", "assist-gate", server, "list", "sha256:c")
        # Withdrawing a release takes the persons' grants with it.
        await s.request(server, "search", person, "Anna")
        await s.withdraw(server, "search", "erik")
        out["cascade"] = (server, "search", person) not in await s.persons()
        await s.withdraw(server, "list", "erik")
        out["chain"] = await _chain(server + "/")
        return out

    out = asyncio.run(go())
    assert out["released"] == {
        (server, "search"): Release("sha256:a", PERSONS),
        (server, "list"): Release("sha256:b", ALL),
    }
    assert out["asked"] == (REQUESTED, "Anna") and out["granted"] == (GRANTED, "Anna")
    assert out["revoked"] is True and out["cascade"] is True
    assert out["chain"] == [
        "tool.released",
        "tool.released",
        "tool.granted",
        "tool.revoked",
        "tool.changed",
        "tool.withdrawn",
        "tool.withdrawn",
    ]


@pytest.mark.req("SE-52", "AR-05")
def test_calls_are_only_counted_and_no_other_service_reads_the_tables() -> None:
    server, person = f"s{uuid.uuid4().hex[:8]}", f"p-{uuid.uuid4().hex[:8]}"

    async def go() -> tuple[int, int, set[str], set[str], list[str], list[bool]]:
        s = DbToolStore(GATE_DSN)
        for outcome in ("ok", "ok", "ASSIST-TOOLS-FAILED"):
            await s.count(person, "2026-11-20", server, "search", outcome)
        today, other = await s.used(person, "2026-11-20"), await s.used(person, "2026-11-21")
        await s.switch(person, server, on=False)
        await s.switch(person, server, on=False)
        off = await s.off(person)
        await s.switch(person, server, on=True)
        on = await s.off(person)
        refused = []
        for dsn in (CORE_DSN, API_DSN):
            con = await asyncpg.connect(dsn)
            try:
                await con.fetch("SELECT 1 FROM assist.tool_usage LIMIT 1")
                refused.append(False)
            except asyncpg.InsufficientPrivilegeError:
                refused.append(True)
            finally:
                await con.close()
        # Counting leaves no trace of a single read in the chain.
        return today, other, off, on, await _chain(server + "/"), refused

    today, other, off, on, chain, refused = asyncio.run(go())
    assert (today, other) == (3, 0)
    assert off == {server} and on == set()
    assert chain == [] and refused == [True, True]


@pytest.mark.req("SE-03", "SE-52")
@pytest.mark.sector("E-14", "E-22")
def test_a_person_who_left_is_removed_and_old_counts_go() -> None:
    server = f"s{uuid.uuid4().hex[:8]}"
    gone, stays = f"p-{uuid.uuid4().hex[:8]}", f"p-{uuid.uuid4().hex[:8]}"

    async def go() -> tuple[list[str], int, int, int, int, list[str]]:
        s = DbToolStore(GATE_DSN)
        await s.release(server, "search", "sha256:a", PERSONS, "erik")
        for person in (gone, stays):
            await s.request(server, "search", person, "N")
            await s.switch(person, server, on=False)
            await s.count(person, "2026-11-20", server, "search", "ok")
        await s.count(stays, "2026-08-01", server, "search", "ok")
        await s.forget(gone, "erik")
        left = sorted(k[2] for k in await s.persons() if k[0] == server)
        used_gone, used_stays = await s.used(gone, "2026-11-20"), await s.used(stays, "2026-11-20")
        off_gone = len(await s.off(gone))
        await s.purge("2026-08-22")
        old = await s.used(stays, "2026-08-01")
        api = await asyncpg.connect(API_DSN)
        try:
            rows = await api.fetch(
                "SELECT action FROM assist.governance WHERE object = $1 ORDER BY seq", gone
            )
        finally:
            await api.close()
        await s.withdraw(server, "search", "erik")
        return left, used_gone, used_stays, off_gone, old, [str(r["action"]) for r in rows]

    left, used_gone, used_stays, off_gone, old, chain = asyncio.run(go())
    assert left == [stays] and (used_gone, used_stays, off_gone, old) == (0, 1, 0, 0)
    assert chain == ["tool.person_removed"]
