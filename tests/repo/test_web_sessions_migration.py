"""The session table of the pages in assist-db (ASS-03, SE-56; ADR 0061).

Read from the migrations as they are applied: digests instead of the id, the
person and the provider's session, the tokens only in the sealed columns, and
only assist-api with a right on it. The live proof is in
`tests/guarantee/test_web_sessions_live.py`.
"""

from __future__ import annotations

import re

import pytest

from app.db.migrate import down_migrations, migrations


def _sql(parts: list[tuple[int, str]]) -> str:
    return "\n".join(re.sub(r"--[^\n]*", "", sql) for _, sql in parts)


def _table() -> str:
    found = re.search(
        r"CREATE TABLE assist\.web_sessions \((.*?)\n\);", _sql(migrations()), re.DOTALL
    )
    assert found is not None
    return found.group(1)


@pytest.mark.req("AR-18", "SE-56")
def test_the_table_holds_digests_and_sealed_columns_only() -> None:
    body = _table()
    columns = re.findall(r"^\s+(\w+)\s", body, re.MULTILINE)
    assert columns == [
        "id_hash",
        "person_ref",
        "sid_ref",
        "ciphertext",
        "nonce",
        "wrapped_key",
        "key_nonce",
        "key_version",
        "refresh_at",
        "expires_at",
        "created_at",
    ]
    flat = " ".join(body.split())
    assert "id_hash text PRIMARY KEY CHECK (id_hash ~ '^[0-9a-f]{64}$')" in flat
    assert "person_ref text NOT NULL CHECK (person_ref ~ '^[0-9a-f]{64}$')" in flat
    # No column may hold a token or the person in clear.
    assert not re.search(r"\b(token|access|refresh_token|id_token|person|sub|subject)\b", flat)


@pytest.mark.req("AR-18", "AR-10")
def test_only_assist_api_has_a_right_on_the_sessions() -> None:
    sql = " ".join(_sql(migrations()).split())
    grants = [g.strip() for g in sql.split(";") if "web_sessions" in g and "GRANT" in g]
    assert grants == ["GRANT SELECT, INSERT, DELETE ON assist.web_sessions TO assist_api"]


@pytest.mark.req("OP-06")
def test_the_step_back_drops_the_table() -> None:
    [(version, _)] = [(v, s) for v, s in migrations() if "CREATE TABLE assist.web_sessions" in s]
    downs = dict(down_migrations())
    assert "DROP TABLE assist.web_sessions;" in downs[version]
