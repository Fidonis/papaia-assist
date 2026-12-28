"""Smoke test of the running development stack (OP-09): `make dev-up`, then `make dev-smoke`."""

from __future__ import annotations

import asyncio
import imaplib
import smtplib
import time
from pathlib import Path

import asyncpg
import httpx
import pytest
from dev_identity import dev_auth

from app.auth.client_key import assertion

pytestmark = pytest.mark.live

VALUES = dict(
    line.split("=", 1)
    for line in (Path(__file__).resolve().parents[2] / "docker/dev/dev-values.conf")
    .read_text()
    .splitlines()
    if line and not line.startswith("#") and "=" in line
)


@pytest.mark.req("OP-09")
def test_database_answers() -> None:
    async def go() -> int:
        con = await asyncpg.connect(
            host="127.0.0.1",
            port=56432,
            user="assist_owner",
            password=VALUES["ASSIST_DEV_DB_PASSWORD"],
            database="assist",
        )
        try:
            return int(await con.fetchval("SELECT 1"))
        finally:
            await con.close()

    assert asyncio.run(go()) == 1


@pytest.mark.req("OP-09")
@pytest.mark.stack
def test_identity_service_has_the_realm_with_synthetic_persons() -> None:
    r = httpx.get("http://localhost:56080/realms/papaia/.well-known/openid-configuration")
    assert r.status_code == 200
    token_url = "http://localhost:56080/realms/papaia/protocol/openid-connect/token"
    r = httpx.post(
        token_url,
        data={
            "grant_type": "password",
            "username": "ben",
            "password": VALUES["ASSIST_DEV_USER_PASSWORD"],
            "scope": "openid",
            **assertion(dev_auth("assist-web"), "assist-web", token_url, time.time()),
        },
    )
    assert r.status_code == 200, r.text


@pytest.mark.req("OP-09")
@pytest.mark.stack
def test_model_gateway_offers_the_local_routes() -> None:
    r = httpx.get(
        "http://localhost:56400/v1/models",
        headers={"Authorization": f"Bearer {VALUES['ASSIST_DEV_LITELLM_MASTER_KEY']}"},
    )
    names = {m["id"] for m in r.json()["data"]}
    assert {"local-small", "local-medium"} <= names


@pytest.mark.req("OP-09")
@pytest.mark.stack
def test_mail_stand_in_accepts_smtp_and_imap() -> None:
    with smtplib.SMTP("127.0.0.1", 56025, timeout=10) as s:
        assert s.noop()[0] == 250
    imap = imaplib.IMAP4("127.0.0.1", 56143)
    try:
        assert imap.login("anna@example.test", VALUES["ASSIST_DEV_MAIL_PASSWORD"])[0] == "OK"
    finally:
        imap.logout()
