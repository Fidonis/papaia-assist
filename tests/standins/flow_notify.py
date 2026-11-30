"""Stand-in of papaia Flow as sender of notifications over a webhook channel.

Builds what Flow's worker hands to its provider `http` and what that provider
puts on the wire: one CloudEvents 1.0 envelope in structured mode, compact
JSON with unescaped text, signed in the Standard Webhooks style with the
`webhook-id` equal to the id of the event. Only what the receiving side reads.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from typing import Any

CONSOLE = "https://flow.example.org"
MEDIA_TYPE = "application/cloudevents+json"
# What happened, as the assistant channel names it in `data.event`.
EVENTS = {
    "approval": "task.created",
    "added": "task.created",
    "reminder": "task.created",
    "closed": "task.closed",
    "completed": "run.completed",
}


def event(  # noqa: PLR0913 - the fields of one delivery
    delivery: int,
    person: str,
    title: str,
    *,
    kind: str = "step",
    urgency: str = "info",
    notification: int = 812,
    link: str | None = None,
    console: str = CONSOLE,
    run: int | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "notification": notification,
        "kind": kind,
        "person": person,
        "title": title,
        "urgency": urgency,
        "link": link if link is not None else f"{console}/notifications/{notification}",
    }
    if kind in EVENTS:
        data["event"] = EVENTS[kind]
    if run is not None:
        # The run the notice is about, as a receiver that watches runs reads it.
        data["run"] = run
    return {
        "specversion": "1.0",
        "id": f"flow-notification-{delivery}",
        "source": f"{console}/notifications",
        "type": "flow.notification",
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": data,
    }


def body_of(envelope: dict[str, Any]) -> bytes:
    return json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def signature(secret: bytes, msg_id: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret, f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode("ascii")


def signed(
    envelope: dict[str, Any], secret: bytes, *, now: float | None = None
) -> tuple[bytes, dict[str, str]]:
    """Body and headers of one delivery as the sender puts them on the wire."""
    body = body_of(envelope)
    stamp = int(time.time() if now is None else now)
    msg_id = str(envelope.get("id", ""))
    return body, {
        "Content-Type": MEDIA_TYPE,
        "webhook-id": msg_id,
        "webhook-timestamp": str(stamp),
        "webhook-signature": signature(secret, msg_id, stamp, body),
    }
