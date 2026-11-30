"""Ports of the delivery towards the platform (F-ASS-15, ADR 0053).

`HttpPrefs` reads the person's notification preference from the preference
store of the platform with the service account `svc-assist-notify` (role
`prefs-read`, D-02) and keeps each answer at most 300 s. It asks for the five
notification fields and nothing else. The token names the audience
`papaia-prefs`; the store also checks the client against its allow list.

`SmtpMailer` hands a finished mail to the mail relay of the platform, which
sends every mail of the installation under one sender and refuses
attachments (W-24, KE-25).
"""

from __future__ import annotations

import asyncio
import smtplib
import time
from collections.abc import Callable
from email.message import EmailMessage
from urllib.parse import quote

import httpx

from app.core.delivery import PREFS_TTL_S, MailError, Prefs, PrefsError, parse_prefs

TOKEN_MARGIN_S = 30
# The store takes only tokens issued for its audience (realm mapper, CORE-006).
AUDIENCE = "papaia-prefs"
SUBJECT_MAX = 255
SMTP_TIMEOUT_S = 10
# Only the notification fields; the store refuses any other (PLT-84-A3).
FIELDS = "preferred_channel,fallback_channel,fallback_after,quiet_hours,time_zone"


class HttpPrefs:
    def __init__(  # noqa: PLR0913 - the store, the account and the clock
        self,
        http: httpx.AsyncClient,
        *,
        base_url: str,
        token_url: str,
        client_id: str,
        client_secret: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.http, self.base_url, self.token_url = http, base_url.rstrip("/"), token_url
        self.client_id, self._secret, self.clock = client_id, client_secret, clock
        self._token, self._until = "", 0.0
        self._cache: dict[str, tuple[float, Prefs]] = {}

    async def _bearer(self) -> str:
        if self._token and self.clock() < self._until - TOKEN_MARGIN_S:
            return self._token
        try:
            r = await self.http.post(
                self.token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": self._secret,
                    "audience": AUDIENCE,
                },
            )
            body = r.json()
        except (httpx.HTTPError, ValueError):
            raise PrefsError("token") from None
        if r.status_code != httpx.codes.OK or not isinstance(body.get("access_token"), str):
            raise PrefsError("token")
        self._token = body["access_token"]
        expires = body.get("expires_in", 60)
        self._until = self.clock() + (float(expires) if isinstance(expires, int) else 60.0)
        return self._token

    async def prefs(self, person: str) -> Prefs:
        if not person or len(person) > SUBJECT_MAX:
            raise PrefsError("person")
        now = self.clock()
        kept = self._cache.get(person)
        if kept is not None and now - kept[0] < PREFS_TTL_S:
            return kept[1]
        url = f"{self.base_url}/api/v1/preferences/{quote(person, safe='')}"
        try:
            r = await self.http.get(
                url,
                params={"fields": FIELDS},
                headers={"Authorization": f"Bearer {await self._bearer()}"},
            )
            doc = r.json()
        except (httpx.HTTPError, ValueError):
            raise PrefsError("unreachable") from None
        if r.status_code != httpx.codes.OK:
            raise PrefsError("refused")
        prefs = parse_prefs(doc)
        self._cache = {k: v for k, v in self._cache.items() if now - v[0] < PREFS_TTL_S}
        self._cache[person] = (now, prefs)
        return prefs


class SmtpMailer:
    """The relay of the platform on the internal network; no login, no attachment."""

    def __init__(self, host: str, port: int, *, starttls: bool = False) -> None:
        self.host, self.port, self.starttls = host, port, starttls

    def _send(self, mail: EmailMessage) -> None:
        with smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT_S) as smtp:
            if self.starttls:
                smtp.starttls()
            smtp.send_message(mail)

    async def send(self, mail: EmailMessage) -> None:
        try:
            await asyncio.to_thread(self._send, mail)
        except (OSError, smtplib.SMTPException) as exc:
            raise MailError(type(exc).__name__) from None
