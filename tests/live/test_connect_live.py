"""Fido's mailbox through the live connection registry (FA-11, SE-04; ADR 0020).

Runs against the registry of papaia ADR 0021 on 127.0.0.1:56520,
the development Keycloak and the development mail server. The registry comes
from its own repository; start it with
`CONNECT_DB_URL=... CONNECT_OIDC_ISSUER=http://localhost:56080/realms/papaia
CONNECT_PERSON_CLIENTS=assist-web CONNECT_SERVICE_CLIENTS=assist-core=assist
uv run python -m papaia_connect.main` (port 8080 mapped to 56520).
"""

from __future__ import annotations

import asyncio
import smtplib
import time
import uuid
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from dev_identity import dev_auth

from app.auth.client_key import assertion
from app.connectors.connect import ConnectClient, ServiceToken
from app.connectors.registry_workspace import RegistryWorkspace
from app.core.turn_gate import SourceUnavailableError

pytestmark = [pytest.mark.live, pytest.mark.stack]

REGISTRY = "http://127.0.0.1:56520"
ISSUER = "http://localhost:56080/realms/papaia"
MAIL, IMAP, SMTP, MAIL_PW = "127.0.0.1", 56143, 56025, "dev-only-mail"


def _values() -> dict[str, str]:
    lines = Path("docker/dev/dev-values.conf").read_text().splitlines()
    return dict(x.split("=", 1) for x in lines if "=" in x and not x.startswith("#"))


def _person(username: str) -> str:
    v = _values()
    token_url = f"{ISSUER}/protocol/openid-connect/token"
    r = httpx.post(
        token_url,
        data={
            "grant_type": "password",
            "username": username,
            "password": v["ASSIST_DEV_USER_PASSWORD"],
            **assertion(dev_auth("assist-web"), "assist-web", token_url, time.time()),
        },
    )
    r.raise_for_status()
    return str(r.json()["access_token"])


def _call(method: str, path: str, token: str, json: Any = None) -> httpx.Response:
    return httpx.request(
        method, f"{REGISTRY}{path}", headers={"Authorization": f"Bearer {token}"}, json=json
    )


@pytest.fixture
def registry_up() -> None:
    try:
        httpx.get(f"{REGISTRY}/healthz", timeout=2).raise_for_status()
    except httpx.HTTPError:
        pytest.fail("the connection registry does not run on 127.0.0.1:56520")


@pytest.mark.req("FA-11", "SE-04")
def test_a_person_adds_the_mailbox_once_and_fido_reads_it(registry_up: None) -> None:
    dora, anna, ben = (_person(p) for p in ("dora", "anna", "ben"))
    anna_id = jwt.decode(anna, options={"verify_signature": False})["sub"]
    ben_id = jwt.decode(ben, options={"verify_signature": False})["sub"]
    target = {
        "protocol": "imap",
        "host": MAIL,
        "port": IMAP,
        "tls": False,
        "max_class": "personal",
        "groups": ["user"],
    }
    t = _call("POST", "/api/v1/targets", dora, json=target)
    assert t.status_code == 201, t.text
    assert t.json()["state"] == "approved"  # one administrator suffices by default
    # Accounts of earlier runs or of the demo would be read first; the
    # development registry holds nothing that must survive this test.
    for old in _call("GET", "/api/v1/me/accounts", anna).json()["accounts"]:
        assert _call("DELETE", f"/api/v1/me/accounts/{old['id']}", anna).status_code == 204
    a = _call(
        "POST",
        "/api/v1/me/accounts",
        anna,
        json={
            "target": t.json()["id"],
            "label": "Postfach",
            "username": "ben@example.test",
            "secret": {"password": MAIL_PW},
            "services": ["assist"],
        },
    )
    assert a.status_code == 201 and MAIL_PW not in a.text

    subject = f"Registerprobe {uuid.uuid4().hex[:8]}"
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "kunde@example.org", "ben@example.test", subject
    msg.set_content("Bitte um Rückruf.")
    with smtplib.SMTP(MAIL, SMTP) as s:
        s.send_message(msg)

    async def go() -> None:
        v = _values()
        async with httpx.AsyncClient() as kc, httpx.AsyncClient(base_url=REGISTRY) as reg:
            token = ServiceToken(
                kc,
                ISSUER,
                client_id="assist-core",
                client_secret=v["ASSIST_DEV_CORE_CLIENT_SECRET"],
            )
            # The development mail server speaks no TLS.
            client = ConnectClient(reg, token, service="assist", allow_plaintext=True)
            mails = await RegistryWorkspace(client, person=anna_id).mail_unread()
            assert any(m.subject == subject for m in mails)
            with pytest.raises(SourceUnavailableError) as exc:
                await RegistryWorkspace(client, person=ben_id).mail_unread()
            assert exc.value.code == "ASSIST-SOURCE-NOT-CONNECTED"

    try:
        asyncio.run(go())
    finally:
        _call("DELETE", f"/api/v1/me/accounts/{a.json()['id']}", anna)
        _call("POST", f"/api/v1/targets/{t.json()['id']}/withdraw", dora)
