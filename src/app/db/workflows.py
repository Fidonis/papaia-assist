"""Releases and drafts of workflow starts in assist-db (ADR 0029).

`DbReleases` belongs to assist-gate: a release or its withdrawal enters the
governance chain in the same transaction. `DbDrafts` belongs to assist-core;
a draft past its end is never returned.
"""

from __future__ import annotations

import json

import asyncpg

from app.core.workflow_start import Draft


class DbReleases:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def pins(self) -> dict[str, str]:
        con = await asyncpg.connect(self.dsn)
        try:
            rows = await con.fetch("SELECT workflow, pin FROM assist.workflow_releases")
        finally:
            await con.close()
        return {str(r["workflow"]): str(r["pin"]) for r in rows}

    async def put(self, workflow: str, pin: str, by: str) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                await con.execute(
                    "INSERT INTO assist.workflow_releases (workflow, pin, released_by)"
                    " VALUES ($1, $2, $3) ON CONFLICT (workflow) DO UPDATE"
                    " SET pin = $2, released_by = $3, released_at = now()",
                    workflow,
                    pin,
                    by,
                )
                await con.execute(
                    "SELECT assist.gov_append('workflow.released', $1, $2, $3::jsonb)",
                    workflow,
                    by,
                    json.dumps({"pin": pin}),
                )
        finally:
            await con.close()

    async def delete(self, workflow: str, by: str) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            async with con.transaction():
                gone = await con.fetchval(
                    "DELETE FROM assist.workflow_releases WHERE workflow = $1 RETURNING pin",
                    workflow,
                )
                if gone is not None:
                    await con.execute(
                        "SELECT assist.gov_append('workflow.withdrawn', $1, $2, $3::jsonb)",
                        workflow,
                        by,
                        json.dumps({"pin": gone}),
                    )
        finally:
            await con.close()


class DbDrafts:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def get(self, assistant: str, room: str) -> Draft | None:
        con = await asyncpg.connect(self.dsn)
        try:
            raw = await con.fetchval(
                "SELECT body::text FROM assist.workflow_drafts"
                " WHERE assistant = $1 AND room = $2 AND expires_at > now()",
                assistant,
                room,
            )
        finally:
            await con.close()
        return Draft.from_json(raw) if raw else None

    async def put(self, assistant: str, room: str, draft: Draft | None) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            if draft is None:
                await con.execute(
                    "DELETE FROM assist.workflow_drafts WHERE assistant = $1 AND room = $2",
                    assistant,
                    room,
                )
            else:
                await con.execute(
                    "INSERT INTO assist.workflow_drafts (assistant, room, body, expires_at)"
                    " VALUES ($1, $2, $3::jsonb, to_timestamp($4))"
                    " ON CONFLICT (assistant, room) DO UPDATE"
                    " SET body = $3::jsonb, expires_at = to_timestamp($4)",
                    assistant,
                    room,
                    draft.to_json(),
                    draft.expires,
                )
        finally:
            await con.close()
