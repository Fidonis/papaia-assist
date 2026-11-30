"""The module reads mail accounts from the platform's connection registry (FA-11, SE-04).

Checked against a stand-in of the registry (tests/standins/connect.py).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from standins.connect import StandInRegistry

from app.connectors.connect import (
    ConnectClient,
    ConnectError,
    Login,
    ServiceToken,
)
from app.connectors.registry_workspace import CalDavReader, RegistryWorkspace
from app.core.turn_gate import SourceUnavailableError


async def _token() -> str:
    return "svc-token"


def client(reg: StandInRegistry) -> ConnectClient:
    return ConnectClient(reg.client(), _token, service="assist")


@pytest.mark.req("FA-11", "SE-04")
def test_the_mail_login_of_the_person_comes_sealed_from_the_registry() -> None:
    reg = StandInRegistry()
    aid = reg.add("anna-id", host="imap.example.test", port=993, password="pw-anna")
    reg.add("ben-id", password="pw-ben")

    async def go() -> None:
        c = client(reg)
        [acc] = await c.accounts("anna-id", protocol="imap")
        assert acc.id == aid and acc.host == "imap.example.test" and acc.tls
        login = await c.login("anna-id", acc)
        assert login == Login("imap.example.test", 993, True, "anna", "pw-anna")
        assert "pw-anna" not in repr(login)

    asyncio.run(go())


@pytest.mark.req("SE-04")
def test_the_registry_refuses_another_persons_account() -> None:
    reg = StandInRegistry()
    aid = reg.add("anna-id")

    async def go() -> None:
        c = client(reg)
        [acc] = await c.accounts("anna-id")
        with pytest.raises(ConnectError) as exc:
            await c.login("ben-id", acc)
        assert exc.value.code == "CONNECT-NOT-ALLOWED"
        assert reg.uses == []
        assert aid

    asyncio.run(go())


@pytest.mark.req("SE-04")
def test_an_unreachable_registry_is_an_error_not_a_fallback() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    async def go() -> None:
        c = ConnectClient(
            httpx.AsyncClient(transport=httpx.MockTransport(down), base_url="http://r"),
            _token,
            service="assist",
        )
        with pytest.raises(ConnectError) as exc:
            await c.accounts("anna-id")
        assert exc.value.code == "CONNECT-UNREACHABLE"

    asyncio.run(go())


@pytest.mark.req("SE-02")
def test_the_service_token_is_reused_until_shortly_before_it_expires() -> None:
    calls: list[dict[str, str]] = []
    now = [1000.0]

    def kc(request: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        calls.append(form)
        return httpx.Response(200, json={"access_token": f"t{len(calls)}", "expires_in": 300})

    async def go() -> None:
        tok = ServiceToken(
            httpx.AsyncClient(transport=httpx.MockTransport(kc)),
            "http://kc/realms/papaia",
            client_id="assist-core",
            client_secret="s3cret",
            clock=lambda: now[0],
        )
        assert await tok() == "t1"
        now[0] += 200
        assert await tok() == "t1"
        now[0] += 80  # within 30 s of the end
        assert await tok() == "t2"
        assert calls[0]["grant_type"] == "client_credentials"

    asyncio.run(go())


class Recorder:
    def __init__(self) -> None:
        self.logins: list[Login] = []

    def __call__(self, login: Login) -> Any:
        self.logins.append(login)
        raise _StopError


class _StopError(Exception):
    pass


@pytest.mark.req("FA-11", "SE-04")
def test_the_workspace_logs_in_with_the_registry_account_for_every_call() -> None:
    reg = StandInRegistry()
    reg.add("anna-id", host="imap.example.test", port=143, tls=False, password="pw-anna")
    rec = Recorder()
    # A server without TLS only with the development switch (ADR 0026).
    plain = ConnectClient(reg.client(), _token, service="assist", allow_plaintext=True)
    ws = RegistryWorkspace(plain, person="anna-id", connect=rec)

    async def go() -> None:
        for _ in range(2):
            with pytest.raises(_StopError):
                await ws.mail_unread()

    asyncio.run(go())
    assert [x.port for x in rec.logins] == [143, 143]
    assert rec.logins[0].password == "pw-anna" and not rec.logins[0].tls
    assert len(reg.uses) == 2  # sealed for one call each, nothing kept


@pytest.mark.req("FA-11")
def test_without_a_mail_account_the_source_is_not_connected() -> None:
    reg = StandInRegistry()
    reg.add("anna-id", protocol="caldav")
    ws = RegistryWorkspace(client(reg), person="anna-id", connect=Recorder())

    async def go() -> None:
        with pytest.raises(SourceUnavailableError) as exc:
            await ws.mail_unread()
        assert exc.value.code == "ASSIST-SOURCE-NOT-CONNECTED"
        assert await ws.calendar_today() == []

    asyncio.run(go())


@pytest.mark.req("FA-11")
def test_a_registry_failure_makes_the_source_unavailable() -> None:
    reg = StandInRegistry(token="other")
    ws = RegistryWorkspace(client(reg), person="anna-id", connect=Recorder())

    async def go() -> None:
        with pytest.raises(SourceUnavailableError) as exc:
            await ws.mail_unread()
        assert exc.value.code == "ASSIST-SOURCE-UNAVAILABLE"

    asyncio.run(go())


ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261118T100000
DTEND;TZID=Europe/Berlin:20261118T110000
SUMMARY:Teamrunde
END:VEVENT
BEGIN:VEVENT
DTSTART:20261118T130000Z
DTEND:20261118T140000Z
SUMMARY:Arzttermin
CLASS:PRIVATE
END:VEVENT
END:VCALENDAR
"""


def caldav(seen: list[httpx.Request]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = (
            '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
            'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response><d:href>/cal/anna/1.ics'
            "</d:href><d:propstat><d:prop><c:calendar-data>"
            + ICS.replace("&", "&amp;").replace("<", "&lt;")
            + "</c:calendar-data></d:prop></d:propstat></d:response></d:multistatus>"
        )
        return httpx.Response(207, text=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.req("FA-20", "DS-04", "SE-04")
def test_the_calendar_of_today_comes_from_the_registry_account() -> None:
    reg = StandInRegistry()
    reg.add(
        "anna-id",
        protocol="caldav",
        host="dav.example.test",
        port=443,
        password="pw-cal",
        path="/cal/anna/",
    )
    seen: list[httpx.Request] = []
    now = datetime(2026, 11, 18, 8, 0, tzinfo=UTC)
    reader = CalDavReader(caldav(seen), zone="Europe/Berlin", clock=lambda: now)
    ws = RegistryWorkspace(client(reg), person="anna-id", connect=Recorder(), calendar=reader)
    items = asyncio.run(ws.calendar_today())
    [req] = seen
    assert req.method == "REPORT" and str(req.url) == "https://dav.example.test/cal/anna/"
    assert req.headers["Depth"] == "1"
    assert req.headers["Authorization"].startswith("Basic ")
    assert b'start="20261117T230000Z" end="20261118T230000Z"' in req.content
    assert [i.subject for i in items] == ["10:00-11:00 Teamrunde", "14:00-15:00 busy"]
    assert all(i.foreign for i in items)  # the organiser is not known: reader only (AR-04)
    assert "Arzttermin" not in repr(items)


@pytest.mark.req("FA-20")
def test_without_a_calendar_account_the_calendar_is_not_connected() -> None:
    reg = StandInRegistry()
    reg.add("anna-id")  # only mail
    reader = CalDavReader(caldav([]), zone="Europe/Berlin")
    ws = RegistryWorkspace(client(reg), person="anna-id", connect=Recorder(), calendar=reader)
    with pytest.raises(SourceUnavailableError) as exc:
        asyncio.run(ws.calendar_today())
    assert exc.value.code == "ASSIST-SOURCE-NOT-CONNECTED"


@pytest.mark.req("FA-20")
def test_a_calendar_server_error_makes_the_calendar_unavailable() -> None:
    reg = StandInRegistry()
    reg.add("anna-id", protocol="caldav", path="/cal/anna/")

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    reader = CalDavReader(
        httpx.AsyncClient(transport=httpx.MockTransport(broken)), zone="Europe/Berlin"
    )
    ws = RegistryWorkspace(client(reg), person="anna-id", connect=Recorder(), calendar=reader)
    with pytest.raises(SourceUnavailableError) as exc:
        asyncio.run(ws.calendar_today())
    assert exc.value.code == "ASSIST-SOURCE-UNAVAILABLE"


@pytest.mark.req("SE-04")
@pytest.mark.parametrize("tamper", ["host", "replayed", "expired"])
def test_a_hand_over_changed_on_the_way_or_stale_is_not_used(tamper: str) -> None:
    """Only the sealed claims name the server; a stale or foreign seal is refused."""
    reg = StandInRegistry()
    reg.add("anna-id", host="imap.example.test", password="pw-anna")
    if tamper == "host":
        reg.clear_host = "attacker.example"
    if tamper == "replayed":
        reg.nonce_override = "nonce-of-an-earlier-call"
    if tamper == "expired":
        reg.lifetime_s = -1

    async def go() -> None:
        c = client(reg)
        [acc] = await c.accounts("anna-id")
        if tamper == "host":
            assert acc.host == "attacker.example"  # the clear listing was changed too
            login = await c.login("anna-id", acc)
            assert login.host == "imap.example.test"
            return
        with pytest.raises(ConnectError) as exc:
            await c.login("anna-id", acc)
        assert exc.value.code == "CONNECT-SEALING"

    asyncio.run(go())


@pytest.mark.req("SE-03", "FA-11")
def test_a_pending_approval_reaches_the_turn_with_its_code() -> None:
    from app.auth.registry_grant import GrantMissingError  # noqa: PLC0415

    async def waiting() -> str:
        raise GrantMissingError("asked", "ASSIST-GRANT-APPROVAL-PENDING", detail="Assist-0042")

    reg = StandInRegistry()
    ws = RegistryWorkspace(
        ConnectClient(reg.client(), waiting, service="assist", allow_plaintext=True),
        person="anna-id",
        connect=Recorder(),
    )
    with pytest.raises(SourceUnavailableError) as exc:
        asyncio.run(ws.mail_unread())
    assert (exc.value.code, exc.value.detail) == ("ASSIST-GRANT-APPROVAL-PENDING", "Assist-0042")
