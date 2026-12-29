"""Fido reads the mailbox with the person's own token (SE-02, SE-03, SE-04; ADR 0027).

Live: the development Keycloak (assist-gate with Standard Token Exchange V2),
assist-db with the gate's role, the registry on 127.0.0.1:56520 started with
`CONNECT_DELEGATE_CLIENTS=assist-gate=assist`, and the development mail
server. The person's grant comes from a password sign-in of the gate client,
which stands in for the browser's code flow (development only).
"""

from __future__ import annotations

import asyncio

import asyncpg
import httpx
import jwt
import pytest
from dev_identity import KeycloakExchange, dev_auth

from app.auth.registry_grant import GateExchange, GrantMissingError, RegistryGrants
from app.auth.sealed import SealedStore
from app.connectors.connect import ConnectClient, ServiceToken
from app.connectors.registry_workspace import RegistryWorkspace
from app.core.turn_gate import SourceUnavailableError
from app.db.grant_lock import Pools
from app.db.registry_grants import DbGrantStore

from .test_connect_live import IMAP, ISSUER, MAIL, MAIL_PW, REGISTRY, _call, _person, _values

pytestmark = pytest.mark.live

GATE_DSN = "postgresql://assist_gate:dev-only-db@127.0.0.1:56432/assist"
API_DSN = "postgresql://assist_api:dev-only-db@127.0.0.1:56432/assist"


@pytest.mark.req("SE-02", "SE-03", "SE-04")
@pytest.mark.stack
def test_fido_reads_the_mailbox_with_the_persons_token_through_the_gate() -> None:  # noqa: PLR0915 - one run end to end
    try:
        httpx.get(f"{REGISTRY}/healthz", timeout=2).raise_for_status()
    except httpx.HTTPError:
        pytest.fail("the connection registry does not run on 127.0.0.1:56520")
    v = _values()
    dora, anna = _person("dora"), _person("anna")
    anna_id = jwt.decode(anna, options={"verify_signature": False})["sub"]
    t = _call(
        "POST",
        "/api/v1/targets",
        dora,
        json={
            "protocol": "imap",
            "host": MAIL,
            "port": IMAP,
            "tls": False,
            "max_class": "personal",
            "groups": ["user"],
        },
    )
    for old in _call("GET", "/api/v1/me/accounts", anna).json()["accounts"]:
        _call("DELETE", f"/api/v1/me/accounts/{old['id']}", anna)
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
    ).json()
    # The person ends the mandate: from now on Fido works only with her token.
    assert _call("DELETE", f"/api/v1/me/mandates/{a['id']}/assist", anna).status_code == 204

    with KeycloakExchange.from_dev_values() as dev:
        offline = dev.grant_for_dev_user("anna").offline_token

    async def go() -> None:
        store = DbGrantStore(Pools(GATE_DSN))
        try:
            async with httpx.AsyncClient() as kc, httpx.AsyncClient(base_url=REGISTRY) as reg:
                grants = RegistryGrants(
                    store,
                    SealedStore.with_new_master_key(),
                    GateExchange(kc, ISSUER, "assist-gate", dev_auth("assist-gate")),
                )
                service = ServiceToken(
                    kc,
                    ISSUER,
                    client_id="assist-core",
                    client_secret=v["ASSIST_DEV_CORE_CLIENT_SECRET"],
                )
                alone = ConnectClient(reg, service, service="assist", allow_plaintext=True)
                with pytest.raises(SourceUnavailableError):  # no mandate, no person token
                    await RegistryWorkspace(alone, person=anna_id).mail_unread()

                await grants.keep(anna_id, offline)

                async def person_token() -> str:
                    return await grants.token(anna_id)

                mine = ConnectClient(reg, person_token, service="assist", allow_plaintext=True)
                await RegistryWorkspace(mine, person=anna_id).mail_unread()
                # the token names anna; the gate will not speak for ben with it
                ben_id = jwt.decode(_person("ben"), options={"verify_signature": False})["sub"]
                with pytest.raises(SourceUnavailableError):
                    await RegistryWorkspace(mine, person=ben_id).mail_unread()

                # the person revokes on the transparency page: no further token
                api = await asyncpg.connect(API_DSN)
                try:
                    gid = await api.fetchval(
                        "SELECT grant_id FROM assist.sealed_grants WHERE person = $1"
                        " AND target = 'papaia-connect'",
                        anna_id,
                    )
                    await api.execute(
                        "INSERT INTO assist.grant_revocations (grant_id, person, revoked_by)"
                        " VALUES ($1, $2, $2)",
                        gid,
                        anna_id,
                    )
                finally:
                    await api.close()
                grants.forget(anna_id)
                with pytest.raises(GrantMissingError):
                    await grants.token(anna_id)

                # a new grant, ended by the person on the page "Connections":
                # the sealed row goes and the session at the provider ends
                with KeycloakExchange.from_dev_values() as dev:
                    again = dev.grant_for_dev_user("anna").offline_token
                await grants.keep(anna_id, again)
                assert await grants.token(anna_id)
                await grants.revoke(anna_id)
                assert not await grants.granted(anna_id)
                with pytest.raises(GrantMissingError):
                    await grants.exchange.renew(again)
        finally:
            await store.pools.close()

    try:
        asyncio.run(go())
    finally:
        _call("DELETE", f"/api/v1/me/accounts/{a['id']}", anna)
        _call("POST", f"/api/v1/targets/{t.json()['id']}/withdraw", dora)


@pytest.mark.req("SE-03")
def test_a_grant_past_its_window_is_gone_in_the_database() -> None:
    import time  # noqa: PLC0415
    import uuid  # noqa: PLC0415

    async def go() -> None:
        store = DbGrantStore(Pools(GATE_DSN))
        person = f"window-{uuid.uuid4().hex[:8]}"
        row = SealedStore.with_new_master_key().seal(
            grant_id="g", person=person, target="papaia-connect", secret=b"offline"
        )
        async with store.locked(person) as rows:
            await rows.put(person, "papaia-connect", uuid.uuid4().hex, row, time.time() + 60)
            assert await store.get(person, "papaia-connect") is not None
            await rows.put(person, "papaia-connect", uuid.uuid4().hex, row, time.time() - 1)
            assert await store.get(person, "papaia-connect") is None
            await rows.drop_grant(person, "papaia-connect", lost=False)
        await store.pools.close()

    asyncio.run(go())
