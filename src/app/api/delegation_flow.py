"""The grant page `assistant:delegation` on assist-api, for the holder assist-gate (F-ASS-07).

`/delegation?return_to=<from>`: the card names the purposes in plain words;
"Vollmacht erteilen" starts the code flow with PKCE at the client
`assist-gate` with `prompt=login` and `max_age=300`, so the person enters
the password exactly once, here at the holder. The code goes to the gate,
which alone redeems it (sicherheit 1.10, ISB-P13). Afterwards, and also on
"Abbrechen", the person returns with `303` to the address `return_to`
stands for in the platform catalog; anything else is discarded and the
person lands on the start page of Assistant. The receipt "Vollmacht erteilt
bis <Datum>." travels as `delegation_until=<YYYY-MM-DD>`; the date is the
end the gate keeps, today plus the maximum age the catalog publishes.

The flow state (state, verifier, person, chosen purposes, return value)
lives in a short-lived cookie signed with a key of the process, as in the
registry grant (ADR 0027).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol
from urllib.parse import urlencode

from app.auth.audit import CATALOG_ID
from app.auth.platform_catalog import DelegationLifetime, PlatformCatalog

COOKIE = "assist_delegation"
PATH = "/delegation"
CALLBACK = "/delegation/callback"
MAX_AGE = 600
FRESH_S = 300
RECEIPT = "delegation_until"
HOLDER = "assist-gate"
# Purposes on the card: form value -> purpose of the gate. The order is the
# card's; only the third is not preset (F-ASS-07, MF-17).
PURPOSES = {
    "event": "assist.event",
    "tools": "assist.tools",
    "room-check": "assist.room-check",
}
PRESET = ("event", "tools")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_AUDIT_CID = re.compile(r"[A-Za-z0-9-]{1,64}")


class DelegationFlowError(Exception):
    pass


class Gate(Protocol):
    async def delegation_grant(
        self,
        person: str,
        code: str,
        verifier: str,
        redirect_uri: str,
        *,
        purposes: list[str],
        max_days: int,
    ) -> dict[str, Any]: ...

    async def delegation_list(self, person: str) -> list[dict[str, Any]]: ...

    async def delegation_revoke(self, person: str, delegation_id: str, purpose: str) -> bool: ...


class CatalogSource(Protocol):
    def get(self) -> PlatformCatalog | None: ...


@dataclass(frozen=True)
class Pending:
    state: str
    verifier: str
    person: str
    chosen: tuple[str, ...]
    return_to: str


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def receipt_date(value: str | None) -> date | None:
    """The date of a receipt parameter, or None for anything else."""
    if not value or not _DATE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


RECEIPT_TEXT = "Delegation granted until {date}."


def receipt_text(value: str | None, lang: str) -> str:
    """ "Vollmacht erteilt bis <Datum>." for a valid receipt parameter, else empty."""
    from app.i18n.catalog import translate  # noqa: PLC0415

    until = receipt_date(value)
    if until is None:
        return ""
    shown = until.strftime("%d.%m.%Y") if lang == "de" else until.isoformat()
    return translate(RECEIPT_TEXT, lang).format(date=shown)


@dataclass
class DelegationFlow:
    gate: Gate
    issuer: str
    client_id: str
    public_url: str
    catalog: CatalogSource
    audit: Callable[[dict[str, Any]], None] | None = None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    _key: bytes = field(default_factory=lambda: secrets.token_bytes(32))

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_url.rstrip('/')}{CALLBACK}"

    @property
    def secure(self) -> bool:
        return self.public_url.startswith("https://")

    def lifetime(self) -> DelegationLifetime | None:
        current = self.catalog.get()
        return None if current is None else current.lifetime

    def own(self, return_to: str) -> str:
        """The return value if the catalog resolves it, else empty (discarded)."""
        current = self.catalog.get()
        return return_to if current and current.resolve_from(return_to) else ""

    def back(self, return_to: str, until: date | None = None) -> str:
        """Where the person returns: the resolved address, else the start page."""
        current = self.catalog.get()
        target = current.resolve_from(return_to) if current else None
        url = target.url if target else "/"
        if until is None:
            return url
        return f"{url}{'&' if '?' in url else '?'}{urlencode({RECEIPT: until.isoformat()})}"

    def flow_link(self, return_to: str) -> str | None:
        """Flow's grant page with the same return value: Flow holds its own delegation."""
        current = self.catalog.get()
        return current.delegation_url("flow", return_to) if current else None

    def _mac(self, body: str) -> str:
        return _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())

    def start(self, person: str, chosen: tuple[str, ...], return_to: str) -> tuple[str, str]:
        """Address of the fresh sign-in at the identity provider and the signed flow cookie."""
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        query = urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                # aud-assist-gate: the gate refreshes the token for itself only.
                "scope": "openid offline_access aud-assist-gate",
                "redirect_uri": self.redirect_uri,
                "state": state,
                "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
                "code_challenge_method": "S256",
                "prompt": "login",
                "max_age": str(FRESH_S),
            }
        )
        flow = {"s": state, "v": verifier, "p": person, "c": list(chosen), "r": return_to}
        body = _b64(json.dumps(flow).encode())
        url = f"{self.issuer.rstrip('/')}/protocol/openid-connect/auth?{query}"
        return url, f"{body}.{self._mac(body)}"

    def pending(self, cookie: str | None, state: str) -> Pending:
        """The flow this process started, if the cookie is its own and the state matches."""
        if not cookie:
            raise DelegationFlowError("no flow")
        body, _, mac = cookie.partition(".")
        if not mac or not hmac.compare_digest(mac, self._mac(body)):
            raise DelegationFlowError("flow cookie not signed by this process")
        flow = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if not hmac.compare_digest(str(flow.get("s", "")), state):
            raise DelegationFlowError("state does not match")
        return Pending(flow["s"], flow["v"], flow["p"], tuple(flow["c"]), flow["r"])

    async def finish(self, flow: Pending, code: str, max_days: int) -> dict[str, Any]:
        purposes = sorted(PURPOSES[c] for c in flow.chosen)
        return await self.gate.delegation_grant(
            flow.person,
            code,
            flow.verifier,
            self.redirect_uri,
            purposes=purposes,
            max_days=max_days,
        )

    def until(self, kept: dict[str, Any]) -> date:
        return datetime.fromtimestamp(float(kept["expires_at"]), UTC).date()

    def record(self, event: str, person: str, delegation_id: str, correlation_id: str) -> None:
        """One `papaia.audit/1` row per grant or revocation; no token, no purpose text."""
        if self.audit is None:
            return
        cid = correlation_id if _AUDIT_CID.fullmatch(correlation_id) else secrets.token_hex(16)
        self.audit(
            {
                "event": event,
                "role": "server",
                "correlation_id": cid,
                "sub": person,
                "identity_kind": "person",
                "service_account": None,
                "azp": HOLDER,
                "aud": HOLDER,
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": "delegation.grant"
                if event == "delegation_granted"
                else "delegation.revoke",
                "effect": "write" if event == "delegation_granted" else "delete",
                "object_ref": {"type": "delegation", "id": delegation_id},
                "result": "allowed",
            }
        )
