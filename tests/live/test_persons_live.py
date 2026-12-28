"""The register of persons on the live development database (ASS-03, AR-10, DS-03).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
from guarantee.test_db_live import HOST, OWNER, PASSWORDS, PORT, _as, run

from app.db.export import export_person
from app.db.migrate import downgrade, migrate, migrations
from app.db.persons import DbPersons

pytestmark = pytest.mark.live

CARLA = "c4a1e0d2-9b7f-4f3e-8a55-6d2b1c0e9f10"
DORA = "d9e8f7a6-1b2c-4d3e-8f90-a1b2c3d4e5f6"


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


async def _owner(db: str) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=HOST, port=PORT, user=OWNER[0], password=OWNER[1], database=db
    )


@pytest.mark.req("AR-10", "SE-10")
def test_assist_api_enters_a_person_once_and_sees_only_her_row() -> None:
    async def body(db: str) -> None:
        persons = DbPersons(_dsn(db, "assist_api"))
        assert await persons.register(CARLA) is True
        assert await persons.register(CARLA) is False
        assert await persons.known(CARLA) and not await persons.known(DORA)
        api = await _as(db, "assist_api")
        try:
            # Without a person, and as another person, the register is empty.
            assert list(await api.fetch("SELECT * FROM assist.persons")) == []
            async with api.transaction():
                await api.execute("SELECT set_config('assist.principal', $1, true)", DORA)
                assert list(await api.fetch("SELECT * FROM assist.persons")) == []
                with pytest.raises(Exception, match="row-level security"):
                    await api.execute("INSERT INTO assist.persons (person) VALUES ($1)", CARLA)
            async with api.transaction():
                await api.execute("SELECT set_config('assist.principal', 'anna', true)")
                # The database takes no id of another format, whatever a service hands it.
                with pytest.raises(asyncpg.CheckViolationError):
                    await api.execute("INSERT INTO assist.persons (person) VALUES ('anna')")
            async with api.transaction():
                await api.execute("SELECT set_config('assist.principal', $1, true)", CARLA)
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await api.execute("DELETE FROM assist.persons")
            # Information for the person: the id and the time, nothing else.
            out = (await export_person(api, caller=CARLA, person=CARLA))["tables"]
            assert [sorted(r) for r in out["persons"]] == [["first_seen", "person"]]
        finally:
            await api.close()
        for role in ("assist_core", "assist_gate", "assist_timer", "assist_reader"):
            con = await _as(db, role)
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await con.fetch("SELECT * FROM assist.persons")
            finally:
                await con.close()

    run(body)


@pytest.mark.req("DS-03", "AR-10")
def test_the_erasure_of_a_leaver_empties_her_entry_and_the_step_back_drops_the_register() -> None:
    async def body(db: str) -> None:
        persons = DbPersons(_dsn(db, "assist_api"))
        await persons.register(CARLA)
        await persons.register(DORA)
        owner = await _owner(db)
        try:
            await owner.execute(
                "SELECT assist.person_deactivate($1, $2, '@carla:x', 'vera-carla')",
                CARLA,
                datetime.now(UTC) - timedelta(days=2),
            )
        finally:
            await owner.close()
        core = await _as(db, "assist_core")
        try:
            async with core.transaction():
                await core.execute("SELECT set_config('assist.principal', $1, true)", CARLA)
                counts = await core.fetchval("SELECT assist.person_erase($1, 1)", datetime.now(UTC))
        finally:
            await core.close()
        assert '"persons": 1' in counts
        assert not await persons.known(CARLA)
        assert await persons.known(DORA)
        owner = await _owner(db)
        try:
            later = [v for v, _ in migrations() if v > 35]
            assert await downgrade(owner, to=35) == later[::-1]
            assert await owner.fetchval("SELECT to_regclass('assist.persons')") is None
            assert await migrate(owner, PASSWORDS) == later
        finally:
            await owner.close()

    run(body)
