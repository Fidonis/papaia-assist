"""The pages' sessions in assist-db with the role of assist-api (AR-18, SE-56; ADR 0061).

Each run creates a fresh database on the development server and drops it.
"""

from __future__ import annotations

import asyncpg
import pytest

from app.api.sessions import SessionRow, digest
from app.auth.sealed import SealedStore
from app.db.web_sessions import DbSessionRows

from .test_db_live import HOST, PORT, _as, run

pytestmark = pytest.mark.live
NOW = 1_800_000_000.0


def _row(session_id: str, person: str, sid: str = "", *, expires: float = NOW + 1800) -> SessionRow:
    id_hash = digest(session_id)
    sealed = SealedStore.with_new_master_key().seal(
        grant_id=id_hash, person=digest(person), target="t", secret=b"sealed"
    )
    return SessionRow(
        id_hash=id_hash,
        person_ref=digest(person),
        sid_ref=digest(sid) if sid else "",
        sealed=sealed,
        refresh_at=NOW + 270,
        expires_at=expires,
    )


def _dsn(db: str, role: str) -> str:
    return f"postgresql://{role}:dev-only-db@{HOST}:{PORT}/{db}"


@pytest.mark.req("AR-18", "SE-56")
def test_the_store_puts_takes_once_and_ends_sessions_with_the_api_role() -> None:
    async def body(db: str) -> None:
        rows = DbSessionRows(_dsn(db, "assist_api"))
        one, two = _row("a" * 43, "anna", "sid-1"), _row("b" * 43, "anna", "sid-2")
        await rows.put(one)
        await rows.put(two)
        got = await rows.get(one.id_hash)
        assert got == one
        # Of two requests with the same id only one gets the row.
        assert await rows.take(one.id_hash) == one
        assert await rows.take(one.id_hash) is None
        assert await rows.end_sid(digest("sid-2")) == [digest("anna")]
        await rows.put(_row("c" * 43, "ben"))
        await rows.put(_row("d" * 43, "ben", expires=NOW - 1))
        assert await rows.purge(NOW) == 1
        assert await rows.end_person(digest("ben")) == 1
        assert await rows.get(digest("c" * 43)) is None

    run(body)


@pytest.mark.req("AR-18", "AR-10")
def test_no_other_service_reads_the_sessions_and_the_table_refuses_clear_values() -> None:
    async def body(db: str) -> None:
        for role in ("assist_core", "assist_gate", "assist_reader", "assist_timer"):
            con = await _as(db, role)
            try:
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await con.fetch("SELECT * FROM assist.web_sessions")
            finally:
                await con.close()
        api = await _as(db, "assist_api")
        try:
            with pytest.raises(asyncpg.CheckViolationError):
                await api.execute(
                    "INSERT INTO assist.web_sessions (id_hash, person_ref, ciphertext, nonce,"
                    " wrapped_key, key_nonce, key_version, refresh_at, expires_at)"
                    " VALUES ('clear-id', 'anna', '\\x01', '\\x02', '\\x03', '\\x04', 1,"
                    " now(), now())"
                )
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await api.execute("UPDATE assist.web_sessions SET expires_at = now()")
        finally:
            await api.close()

    run(body)
