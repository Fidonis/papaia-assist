"""Inlet for conversation events (AR-02, ADR 0005): the checks of the Flow inlet.

- Envelope: CloudEvents 1.0 with `id`, `source`, `type`, `data`.
- Signature: Standard Webhooks (`webhook-id`, `webhook-timestamp`,
  `webhook-signature`), HMAC-SHA256 over `id.timestamp.body` with the secret
  of the event's source; time window 300 s; a webhook id at most once in 24 h.
- Deduplication by (`source`, `id`): a repeated event is dropped, not an error.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from collections.abc import Callable, Mapping
from typing import Any

WINDOW_S = 300
REPLAY_S = 24 * 3600


class InletError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


class Inlet:
    def __init__(
        self, secrets: Mapping[str, str], *, clock: Callable[[], float] = time.time
    ) -> None:
        self.secrets = dict(secrets)
        self.clock = clock
        self._webhook_ids: dict[str, float] = {}
        self._events: dict[tuple[str, str], float] = {}

    def _verify(self, source: str, body: bytes, headers: Mapping[str, str]) -> str:
        h = {k.lower(): v for k, v in headers.items()}
        wid, ts, sigs = h.get("webhook-id"), h.get("webhook-timestamp"), h.get("webhook-signature")
        secret = self.secrets.get(source)
        if not (wid and ts and sigs and secret):
            raise InletError("missing or unknown signature", "ASSIST-INLET-SIGNATURE")
        try:
            key = base64.b64decode(secret.removeprefix("whsec_"))
            stamp = int(ts)
        except (binascii.Error, ValueError):
            raise InletError("malformed signature", "ASSIST-INLET-SIGNATURE") from None
        expected = hmac.new(key, f"{wid}.{stamp}.".encode() + body, hashlib.sha256).digest()
        ok = False
        for part in sigs.split():
            version, _, value = part.partition(",")
            try:
                given = base64.b64decode(value)
            except binascii.Error:
                continue
            ok = ok or (version == "v1" and hmac.compare_digest(given, expected))
        if not ok:
            raise InletError("signature does not match", "ASSIST-INLET-SIGNATURE")
        if abs(self.clock() - stamp) > WINDOW_S:
            raise InletError("outside the time window", "ASSIST-INLET-WINDOW")
        return wid

    def _forget(self, now: float) -> None:
        self._webhook_ids = {k: t for k, t in self._webhook_ids.items() if now - t < REPLAY_S}
        self._events = {k: t for k, t in self._events.items() if now - t < REPLAY_S}

    def receive(self, body: bytes, headers: Mapping[str, str]) -> dict[str, Any] | None:
        try:
            ev = json.loads(body)
        except ValueError:
            raise InletError("not JSON", "ASSIST-INLET-ENVELOPE") from None
        source = ev.get("source") if isinstance(ev, dict) else None
        wid = self._verify(str(source), body, headers)
        if not (
            isinstance(ev, dict)
            and ev.get("specversion") == "1.0"
            and all(isinstance(ev.get(k), str) and ev[k] for k in ("id", "source", "type"))
            and isinstance(ev.get("data"), dict)
        ):
            raise InletError("not a CloudEvents 1.0 envelope", "ASSIST-INLET-ENVELOPE")
        now = self.clock()
        self._forget(now)
        if wid in self._webhook_ids:
            raise InletError("webhook id used before", "ASSIST-INLET-REPLAY")
        self._webhook_ids[wid] = now
        key = (ev["source"], ev["id"])
        if key in self._events:
            return None
        self._events[key] = now
        return ev
