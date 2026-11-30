"""The schema step `assist-migrate` on upgrade (ASS-41-A2, A3; BE-12; OP-06).

The pending migrations run in one transaction under a lock against a second
start; a second run changes nothing; a failing migration or a database of a
newer release leaves the schema as it was and stops the step with its reason.
These checks run against a recording stand-in of the connection; the same
step against PostgreSQL is `tests/guarantee/test_upgrade_canaries_live.py`.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
import pytest

from app.db import migrate as m
from app.services import main as service

PASSWORDS = dict.fromkeys(m.ROLES, "pw-for-tests")
LATEST = max(v for v, _ in m.migrations())


class Recorder:
    """A connection that keeps the bookkeeping table and records each statement."""

    def __init__(self, done: set[int] | None = None, *, fail: int | None = None) -> None:
        self.done = set(done or ())
        self.fail = dict(m.migrations()).get(fail) if fail else None
        self.log: list[tuple[str, int]] = []
        self.depth = 0
        self._staged: set[int] = set()

    @asynccontextmanager
    async def _tx(self) -> Any:
        self.depth += 1
        try:
            yield
        except BaseException:
            self._staged.clear()
            raise
        else:
            if self.depth == 1:
                self.done |= self._staged
                self._staged.clear()
        finally:
            self.depth -= 1

    def transaction(self) -> Any:
        return self._tx()

    async def execute(self, sql: str, *args: object) -> str:
        self.log.append((sql, self.depth))
        if self.fail is not None and sql == self.fail:
            raise asyncpg.UndefinedColumnError("column does not exist")
        if sql.startswith("INSERT INTO public.assist_migrations"):
            self._staged.add(int(str(args[0])))
        return "OK"

    async def fetch(self, sql: str, *args: object) -> list[dict[str, int]]:
        self.log.append((sql, self.depth))
        return [{"version": v} for v in sorted(self.done)]

    async def fetchval(self, sql: str, *args: object) -> int:
        self.log.append((sql, self.depth))
        return 1

    def migrations_run(self) -> list[str]:
        bodies = dict(m.migrations())
        return [s for s, _ in self.log if s in bodies.values()]


def _run(con: Recorder) -> list[int]:
    return asyncio.run(m.migrate(con, PASSWORDS))


@pytest.mark.req("OP-06")
def test_fresh_install_applies_every_migration_in_one_transaction_under_the_lock() -> None:
    con = Recorder()
    assert _run(con) == list(range(1, LATEST + 1))
    first, depth = con.log[0]
    assert "pg_advisory_xact_lock" in first
    assert depth == 1
    # Everything after the lock happens inside that one transaction.
    assert all(d == 1 for _, d in con.log)
    assert con.done == set(range(1, LATEST + 1))


@pytest.mark.req("OP-06")
def test_upgrade_applies_only_the_missing_migrations() -> None:
    # ASS-41-A2: version N with data, upgrade to N+1: only the new step runs.
    con = Recorder(set(range(1, LATEST)))
    assert _run(con) == [LATEST]
    assert con.migrations_run() == [dict(m.migrations())[LATEST]]


@pytest.mark.req("OP-06")
def test_second_run_changes_nothing() -> None:
    # ASS-41-A3: the migration started twice; the second run applies nothing.
    con = Recorder()
    _run(con)
    again = Recorder(con.done)
    assert _run(again) == []
    assert again.migrations_run() == []
    assert not [s for s, _ in again.log if s.startswith("INSERT INTO public.assist_migrations")]


@pytest.mark.req("OP-06")
def test_a_failing_migration_leaves_the_schema_as_it_was() -> None:
    con = Recorder(set(range(1, LATEST - 1)), fail=LATEST)
    with pytest.raises(m.MigrationError) as err:
        _run(con)
    assert con.done == set(range(1, LATEST - 1))  # LATEST - 1 is rolled back as well
    assert f"migration {LATEST}" in str(err.value)
    assert "unchanged" in str(err.value)


@pytest.mark.req("OP-06")
def test_a_database_of_a_newer_release_is_refused_before_any_change() -> None:
    con = Recorder(set(range(1, LATEST + 2)))
    with pytest.raises(m.MigrationError) as err:
        _run(con)
    assert str(LATEST + 1) in str(err.value)
    assert con.migrations_run() == []
    assert not [s for s, _ in con.log if s.startswith(("CREATE ROLE", "ALTER ROLE"))]


@pytest.mark.req("OP-06")
def test_the_step_back_takes_the_same_lock() -> None:
    con = Recorder(set(range(1, LATEST + 1)))
    asyncio.run(m.downgrade(con, to=LATEST - 1))
    assert "pg_advisory_xact_lock" in con.log[0][0]


def _statements(sql: str) -> Iterator[str]:
    # Function bodies ($$ ... $$) hold their own BEGIN/END; only the top level counts.
    outside = re.sub(r"\$\$.*?\$\$", "$$", sql, flags=re.DOTALL)
    for raw in outside.splitlines():
        line = raw.split("--", 1)[0].strip()
        if line:
            yield line


@pytest.mark.req("OP-06")
@pytest.mark.parametrize(("version", "sql"), m.migrations(), ids=lambda v: str(v)[:4])
def test_every_migration_runs_inside_the_one_transaction(version: int, sql: str) -> None:
    for line in _statements(sql):
        upper = line.upper()
        assert not re.match(r"^(BEGIN|COMMIT|ROLLBACK|START TRANSACTION|END)\s*;", upper), (
            version,
            line,
        )
        assert "CONCURRENTLY" not in upper, (version, line)
        assert not upper.startswith("VACUUM"), (version, line)
        # A new enum value cannot be used in the transaction that adds it.
        assert not re.search(r"\bADD\s+VALUE\b", upper), (version, line)


def test_versions_are_one_gapless_sequence() -> None:
    ups = [v for v, _ in m.migrations()]
    assert ups == list(range(1, len(ups) + 1))


@pytest.mark.req("OP-06")
def test_assist_migrate_stops_with_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(con: object, passwords: object) -> list[int]:
        raise m.MigrationError("the database holds migrations this release does not know: 99")

    class Con:
        async def close(self) -> None:
            return None

    async def connect(dsn: str) -> Con:
        return Con()

    for role in m.ROLES:
        monkeypatch.setenv(f"ASSIST_DB_PASSWORD_{role.upper()}", "pw-for-tests")
    monkeypatch.setenv("ASSIST_DB_OWNER_DSN", "postgresql://assist_owner@assist-db/assist")
    monkeypatch.setattr(m, "migrate", refuse)
    monkeypatch.setattr(asyncpg, "connect", connect)
    with pytest.raises(SystemExit) as stop:
        service.migrate_from_env()
    assert str(stop.value).startswith("assist-migrate: ")
    assert "99" in str(stop.value)
