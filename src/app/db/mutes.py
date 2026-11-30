"""Room mutes of assist-core in assist-db (FA-03)."""

from __future__ import annotations

import asyncpg


class DbMutes:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    async def muted(self, assistant: str, instance: str, room: str) -> bool:
        con = await asyncpg.connect(self.dsn)
        try:
            return bool(
                await con.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM assist.room_mutes "
                    "WHERE assistant = $1 AND instance = $2 AND room = $3)",
                    assistant,
                    instance,
                    room,
                )
            )
        finally:
            await con.close()

    async def set(self, assistant: str, instance: str, room: str, *, on: bool) -> None:
        con = await asyncpg.connect(self.dsn)
        try:
            if on:
                await con.execute(
                    "INSERT INTO assist.room_mutes (assistant, instance, room) "
                    "VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
                    assistant,
                    instance,
                    room,
                )
            else:
                await con.execute(
                    "DELETE FROM assist.room_mutes "
                    "WHERE assistant = $1 AND instance = $2 AND room = $3",
                    assistant,
                    instance,
                    room,
                )
        finally:
            await con.close()
