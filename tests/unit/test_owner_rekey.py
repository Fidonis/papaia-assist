"""Memory of an older installation moves to the person id of the platform (ASS-06-A3).

The one-shot schema step reads `ASSIST_MIGRATE_OWNERS` (channel id=person id)
and rekeys the memory entries and their deletion log in one transaction; the
migration sets the label `persoenlich` on every old entry
(tests/repo/test_memory_migration.py). The live variant on assist-db is
tests/live/test_memory_model_live.py.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from app.db.migrate import REKEYED, rekey_owners
from app.services.main import former_owners


class Con:
    """A connection that answers every update with its row count per channel id."""

    def __init__(self, rows: dict[str, int]) -> None:
        self.rows = rows
        self.calls: list[tuple[Any, ...]] = []
        self.open = 0

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        self.open += 1
        yield
        self.open -= 1

    async def execute(self, sql: str, *args: Any) -> str:
        assert self.open == 1, "every statement inside the one transaction"
        self.calls.append((sql, *args))
        if sql.startswith("UPDATE"):
            n = self.rows.get(args[0], 0) if "memory_entries" in sql else 0
            return f"UPDATE {n}"
        return "OK"


def test_every_old_entry_is_rekeyed_to_the_person_and_logged_without_ids() -> None:
    # ASS-06-A3: all entries stay, the owner becomes the person id of the platform.
    con = Con({"@anna:example.test": 2, "@ben:example.test": 1})
    owners = former_owners("@anna:example.test=anna, @ben:example.test=ben")
    counts = asyncio.run(rekey_owners(con, owners))
    assert counts == {"memory_entries": 3, "memory_deletions": 0}
    updates = [c for c in con.calls if c[0].startswith("UPDATE")]
    assert updates == [
        (REKEYED["memory_entries"], "@anna:example.test", "anna"),
        (REKEYED["memory_deletions"], "@anna:example.test", "anna"),
        (REKEYED["memory_entries"], "@ben:example.test", "ben"),
        (REKEYED["memory_deletions"], "@ben:example.test", "ben"),
    ]
    # The row rule is lifted for this transaction only and set again.
    assert con.calls[0][0].endswith("NO FORCE ROW LEVEL SECURITY")
    assert con.calls[-2][0].endswith(" FORCE ROW LEVEL SECURITY")
    assert "NO FORCE" not in con.calls[-2][0]
    [(sql, detail)] = [c for c in con.calls if "gov_append" in c[0]]
    assert json.loads(detail) == counts
    assert "anna" not in detail and "example.test" not in detail


def test_an_owner_that_is_already_the_person_is_left_and_nothing_is_logged() -> None:
    con = Con({"anna": 4})
    counts = asyncio.run(rekey_owners(con, {"anna": "anna"}))
    assert counts == {"memory_entries": 0, "memory_deletions": 0}
    assert not [c for c in con.calls if c[0].startswith("UPDATE") or "gov_append" in c[0]]


@pytest.mark.parametrize(
    "spec",
    ["@anna:example.test", "@anna:example.test=", "=anna", "@anna:example.test=anna bob"],
)
def test_a_mapping_that_is_not_channel_id_to_person_id_stops_the_step(spec: str) -> None:
    with pytest.raises(SystemExit):
        former_owners(spec)


def test_an_empty_mapping_rekeys_nothing() -> None:
    assert former_owners("") == {}
    assert former_owners(" , ") == {}
