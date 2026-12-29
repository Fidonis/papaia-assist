"""Both tables of sealed offline tokens under the one lock of a person (ADR 0039).

`assist.delegations` and `assist.sealed_grants` hold tokens of the same client, and a
session at the identity provider may serve grants of both. Whether one may be ended is
therefore read from both tables, on the connection that holds the lock.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from app.auth.delegations import binding
from app.auth.renewal import DELEGATION, REGISTRY_GRANT, Held
from app.auth.sealed import SealedRow
from app.db.grant_lock import Pools

_REVOKE = (
    "UPDATE assist.delegations SET revoked_at = now(), ciphertext = NULL, nonce = NULL,"
    " wrapped_key = NULL, key_nonce = NULL, key_version = NULL"
    " WHERE id = $1 AND revoked_at IS NULL"
)


def sealed_row(r: Any) -> SealedRow:
    return SealedRow(
        ciphertext=bytes(r["ciphertext"]),
        nonce=bytes(r["nonce"]),
        wrapped_key=bytes(r["wrapped_key"]),
        key_nonce=bytes(r["key_nonce"]),
        key_version=int(r["key_version"]),
    )


class PersonRows:
    """What both kinds of rows share, on one connection."""

    def __init__(self, con: Any) -> None:
        self.con = con

    async def standing(self, person: str) -> list[Held]:
        delegations = await self.con.fetch(
            "SELECT *, expires_at > now() AS running FROM assist.delegations"
            " WHERE person = $1 AND revoked_at IS NULL",
            person,
        )
        grants = await self.con.fetch(
            "SELECT *, (expires_at IS NULL OR expires_at > now()) AND NOT EXISTS"
            " (SELECT 1 FROM assist.grant_revocations v WHERE v.grant_id = g.grant_id)"
            " AS running FROM assist.sealed_grants g WHERE person = $1",
            person,
        )
        return [
            Held(
                DELEGATION,
                str(r["id"]),
                person,
                binding(frozenset(r["purposes"]), int(r["wording"])),
                sealed_row(r),
                bool(r["running"]),
            )
            for r in delegations
        ] + [
            Held(
                REGISTRY_GRANT,
                str(r["grant_id"]),
                person,
                str(r["target"]),
                sealed_row(r),
                bool(r["running"]),
            )
            for r in grants
        ]

    async def drop(self, held: Held, *, lost: bool) -> None:
        if held.table == DELEGATION:
            await self.con.execute(_REVOKE, held.id)
        else:
            await self.drop_grant(held.person, held.binding, lost=lost)

    async def drop_grant(self, person: str, target: str, *, lost: bool) -> str | None:
        async with self.con.transaction():
            gid = await self.con.fetchval(
                "DELETE FROM assist.sealed_grants WHERE person = $1 AND target = $2"
                " RETURNING grant_id",
                person,
                target,
            )
            if gid is not None:
                # Its end is kept: a delegation never takes the place of a withdrawn grant.
                await self.con.execute(
                    "INSERT INTO assist.grant_revocations (grant_id, person, revoked_by)"
                    " VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
                    gid,
                    person,
                    "assist-gate" if lost else person,
                )
                await self.con.execute(
                    "SELECT assist.gov_append($1, $2, $3, $4::jsonb)",
                    "grant.lost" if lost else "grant.revoked",
                    person,
                    "assist-gate" if lost else person,
                    json.dumps({"grant": gid, "target": target}),
                )
            return None if gid is None else str(gid)


class PersonStore:
    """Connects on first use: the gate starts before its database answers.

    Both stores of the gate use the same `Pools` and the same key of the lock.
    """

    def __init__(self, pools: Pools) -> None:
        self.pools = pools

    @asynccontextmanager
    async def _held(self, person: str, *, renewal: bool) -> AsyncIterator[Any]:
        async with self.pools.locked(f"grants:{person}", renewal=renewal) as con:
            yield con
