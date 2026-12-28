"""Ports of the delivery towards the platform (F-ASS-15, ADR 0053).

`HttpPrefs` reads the person's notification preference from the preference
store of the platform with the service account `svc-assist-notify` (role
`prefs-read`, D-02) and keeps each answer at most 300 s. It asks for the five
notification fields and nothing else. The token names the audience
`papaia-prefs`; the store also checks the client against its allow list.

The account signs in with `private_key_jwt`. The core makes its key when the
realm sync creates the account the manifest declares, and replaces it at a
rotation. So the key is read for each token request: a key that comes after
the start, or a new one, takes effect without a restart. Without a usable key
there is no preference, and the reminder goes to the chat window.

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
from papaia_kit.names import exchange_scope

from app.auth.client_key import ClientKeyError, assertion, client_auth
from app.core.delivery import PREFS_TTL_S, MailError, Prefs, PrefsError, parse_prefs

TOKEN_MARGIN_S = 30
# The store takes only tokens issued for its audience. The realm sync gives the
# account the scope of each audience it declares; the account asks for it by name.
AUDIENCE = "papaia-prefs"
SCOPE = exchange_scope(AUDIENCE)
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
        issuer: str,
        client_id: str,
        key_file: str,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.http, self.base_url, self.token_url = http, base_url.rstrip("/"), token_url
        self.issuer, self.client_id, self.key_file = issuer, client_id, key_file
        self.clock, self.wall = clock, wall
        self._token, self._until = "", 0.0
        self._cache: dict[str, tuple[float, Prefs]] = {}

    async def _bearer(self) -> str:
        if self._token and self.clock() < self._until - TOKEN_MARGIN_S:
            return self._token
        try:
            signed = assertion(client_auth(self.key_file), self.client_id, self.issuer, self.wall())
        except ClientKeyError:
            raise PrefsError("key") from None
        try:
            r = await self.http.post(
                self.token_url,
                data={"grant_type": "client_credentials", "scope": SCOPE, **signed},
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
        # Before the try: PrefsError is a ValueError, and its reason is kept.
        bearer = await self._bearer()
        try:
            r = await self.http.get(
                url,
                params={"fields": FIELDS},
                headers={"Authorization": f"Bearer {bearer}"},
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
