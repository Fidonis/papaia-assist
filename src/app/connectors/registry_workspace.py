"""The person's mail and calendar through accounts of the connection registry (ADR 0020).

Mail over IMAP (FA-11), today's calendar over CalDAV (FA-20, DS-04).

For every call the account is looked up again and its credentials are fetched
sealed for that call: a revoked account or a withdrawn target stops at the
next call, and nothing stays in the module. Without a mail account the source
is "not connected"; when the registry fails it is "unavailable". The gate turns
both into a refused step, so the turn still answers.
"""

from __future__ import annotations

import html
import imaplib
import re
import ssl
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.connectors.caldav_calendar import CalendarDataError, busy_from_ics
from app.connectors.connect import (
    AccountInfo,
    ConnectClient,
    ConnectError,
    Login,
)
from app.connectors.imap_workspace import ImapWorkspace
from app.core.content import DataClass
from app.core.turn_gate import MailItem, SourceUnavailableError

PENDING = "ASSIST-GRANT-APPROVAL-PENDING"

Connect = Callable[[Login], Any]


def imap_connect(login: Login) -> imaplib.IMAP4:
    if login.tls:
        c: imaplib.IMAP4 = imaplib.IMAP4_SSL(
            login.host, login.port, ssl_context=ssl.create_default_context()
        )
    else:
        c = imaplib.IMAP4(login.host, login.port)
    c.login(login.username, login.password)
    return c


class CalendarError(Exception):
    """The calendar server refused or failed; the source is unavailable."""


# Calendar data inside a CalDAV multistatus. The answer is read without an XML
# parser: only the text of this one element is taken, unescaped, and handed to
# the iCalendar reader, so no entity or structure of the server's XML is resolved.
_CALENDAR_DATA = re.compile(
    r"<(?:[A-Za-z0-9_-]+:)?calendar-data(?:\s[^>]*)?>(.*?)</(?:[A-Za-z0-9_-]+:)?calendar-data>",
    re.DOTALL,
)
_QUERY = """<?xml version="1.0" encoding="utf-8"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
 <d:prop><c:calendar-data><c:expand start="{start}" end="{end}"/></c:calendar-data></d:prop>
 <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">
  <c:time-range start="{start}" end="{end}"/>
 </c:comp-filter></c:comp-filter></c:filter>
</c:calendar-query>
"""


class CalDavReader:
    """Today's entries of one CalDAV calendar collection (FA-20, DS-04)."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        zone: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.http, self.zone, self.clock = http, ZoneInfo(zone), clock

    async def today(self, login: Login) -> list[MailItem]:
        local = self.clock().astimezone(self.zone)
        start = local.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        fmt = "%Y%m%dT%H%M%SZ"
        scheme = "https" if login.tls else "http"
        url = f"{scheme}://{login.host}:{login.port}{login.path or '/'}"
        body = _QUERY.format(
            start=start.astimezone(UTC).strftime(fmt), end=end.astimezone(UTC).strftime(fmt)
        )
        try:
            r = await self.http.request(
                "REPORT",
                url,
                content=body.encode(),
                headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
                auth=(login.username, login.password),
            )
        except httpx.HTTPError:
            raise CalendarError from None
        if r.status_code != 207:  # noqa: PLR2004 - multistatus
            raise CalendarError
        day = (start.astimezone(UTC), end.astimezone(UTC))
        try:
            entries = [
                e
                for part in _CALENDAR_DATA.findall(r.text)
                for e in busy_from_ics(html.unescape(part), excluded_categories=(), day=day)
            ]
        except CalendarDataError:
            raise CalendarError from None
        entries.sort(key=lambda e: e.start)
        out = []
        for i, e in enumerate(entries):
            span = f"{e.start.astimezone(self.zone):%H:%M}-{e.end.astimezone(self.zone):%H:%M}"
            out.append(
                MailItem(
                    id=f"cal-{i + 1}",
                    sender="",
                    subject=f"{span} {e.title if e.title and not e.busy_only else 'busy'}",
                    body="",
                    data_class=DataClass.INTERNAL,
                    roles=frozenset(),
                    # The organiser is not known here: read through the reader (AR-04).
                    foreign=True,
                )
            )
        return out


class RegistryWorkspace:
    def __init__(
        self,
        registry: ConnectClient,
        *,
        person: str,
        connect: Connect = imap_connect,
        calendar: CalDavReader | None = None,
    ) -> None:
        self.registry, self.person, self._connect = registry, person, connect
        self.calendar = calendar

    async def _login(self, protocol: str) -> Login:
        try:
            accounts: list[AccountInfo] = await self.registry.accounts(
                self.person, protocol=protocol
            )
            if not accounts:
                raise SourceUnavailableError("ASSIST-SOURCE-NOT-CONNECTED")
            return await self.registry.login(self.person, accounts[0])
        except ConnectError as exc:
            if exc.code == PENDING:
                # The person is asked for a tap; the turn names the code (ADR 0027).
                raise SourceUnavailableError(PENDING, detail=exc.detail) from None
            raise SourceUnavailableError("ASSIST-SOURCE-UNAVAILABLE") from None

    async def _mail(self) -> ImapWorkspace:
        login = await self._login("imap")
        return ImapWorkspace(lambda: self._connect(login), own=login.username)

    async def mail_unread(self) -> list[MailItem]:
        return await (await self._mail()).mail_unread()

    async def calendar_today(self) -> list[MailItem]:
        if self.calendar is None:
            return []
        login = await self._login("caldav")
        try:
            return await self.calendar.today(login)
        except CalendarError:
            raise SourceUnavailableError("ASSIST-SOURCE-UNAVAILABLE") from None

    async def mark_done(self, message_id: str) -> None:
        await (await self._mail()).mark_done(message_id)

    async def draft_reply(self, message_id: str, text: str) -> None:
        await (await self._mail()).draft_reply(message_id, text)
