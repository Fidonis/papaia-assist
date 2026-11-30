"""Information and export of all data of one person (DS-08).

One call returns every row of the database that names the person, as JSON.
The caller is always the signed-in person; nobody exports for others (DS-06).

A memory entry blocked because the person may no longer see its source is
listed as blocked, without its content (ASS-06-A5): the export never hands out
what the entry's source no longer lets the person see. The format of the
export is described in `docs/me/papaia-assist.schema.json` (ME-10-A5).
"""

from __future__ import annotations

import json
from typing import Any

import asyncpg

from app.core.memory import BLOCKED

MEMORY_TABLE = "memory_entries"


def without_blocked_content(exported: dict[str, Any]) -> dict[str, Any]:
    """The export with every blocked memory entry stripped of its content."""
    tables = exported.get("tables")
    if not isinstance(tables, dict):
        return exported
    rows = tables.get(MEMORY_TABLE)
    if not isinstance(rows, list):
        return exported
    kept = [
        {k: v for k, v in row.items() if k != "content"}
        if isinstance(row, dict) and row.get("state") == BLOCKED
        else row
        for row in rows
    ]
    return {**exported, "tables": {**tables, MEMORY_TABLE: kept}}


async def export_person(con: asyncpg.Connection, *, caller: str, person: str) -> dict[str, Any]:
    if caller != person:
        raise PermissionError("an export is only for the person themselves")
    # The row rules of the person tables hold in the export too (ADR 0040):
    # it shows the rows of the person set for this transaction, no others.
    async with con.transaction():
        await con.execute("SELECT set_config('assist.principal', $1, true)", person)
        raw = await con.fetchval("SELECT assist.export_person($1)", person)
    return without_blocked_content(dict(json.loads(raw)))
