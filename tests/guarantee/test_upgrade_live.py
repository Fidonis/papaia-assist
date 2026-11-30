"""Open cases survive a restart and an upgrade, and one step back (NF-09, OP-06).

Live on the development database: 100 open cases, a restart of the core
process (new connection), an upgrade by one migration and a step back.
"""

from __future__ import annotations

import pytest

from app.core.content import DataClass
from app.db.cases import DbCases
from app.db.migrate import downgrade, migrate, migrations

from .test_db_live import OWNER, PASSWORDS, _as, run

pytestmark = pytest.mark.live


@pytest.mark.req("OP-06", "NF-09")
def test_hundred_open_cases_survive_restart_upgrade_and_step_back() -> None:
    async def body(db: str) -> None:
        owner = await _as(db, OWNER[0])
        try:
            latest = max(v for v, _ in migrations())
            await downgrade(owner, to=latest - 1)
            core = await _as(db, "assist_core")
            cases = DbCases(core)
            ids = [
                await cases.open(f"p{i % 7}", channel="matrix", data_class=DataClass.INTERNAL)
                for i in range(100)
            ]
            await core.close()  # the core process stops
            core = await _as(db, "assist_core")  # and starts again
            assert sorted(c.id for c in await DbCases(core).open_cases()) == sorted(ids)
            assert await migrate(owner, PASSWORDS) == [latest]  # upgrade
            assert len(await DbCases(core).open_cases()) == 100  # noqa: PLR2004
            await downgrade(owner, to=latest - 1)  # one step back
            assert len(await DbCases(core).open_cases()) == 100  # noqa: PLR2004
            assert await migrate(owner, PASSWORDS) == [latest]
            await core.close()
        finally:
            await owner.close()

    run(body)


def test_every_migration_after_the_first_has_a_step_back() -> None:
    from app.db.migrate import down_migrations  # noqa: PLC0415

    ups = {v for v, _ in migrations()}
    assert {v for v, _ in down_migrations()} == ups - {1}
