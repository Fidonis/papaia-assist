"""Open cases in assist-db (NF-09, OP-06): a restart or an upgrade loses none."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from app.core.content import DataClass


@dataclass(frozen=True)
class StoredCase:
    id: str
    principal: str
    channel: str
    data_class: DataClass


class DbCases:
    def __init__(self, con: asyncpg.Connection) -> None:
        self.con = con

    async def open(self, principal: str, *, channel: str, data_class: DataClass) -> str:
        cid = uuid.uuid4().hex
        await self.con.execute(
            "INSERT INTO assist.cases (id, principal, channel, data_class) VALUES ($1, $2, $3, $4)",
            cid,
            principal,
            channel,
            data_class.name.lower(),
        )
        return cid

    async def close(self, case_id: str) -> None:
        await self.con.execute(
            "UPDATE assist.cases SET state = 'closed', closed_at = now() WHERE id = $1", case_id
        )

    async def open_cases(self) -> list[StoredCase]:
        rows = await self.con.fetch(
            "SELECT id, principal, channel, data_class FROM assist.cases WHERE state = 'open'"
        )
        return [
            StoredCase(r["id"], r["principal"], r["channel"], DataClass[r["data_class"].upper()])
            for r in rows
        ]
