"""Stand-in of papaia Studio as sender of notices for the chat window.

Studio reads the person's preference itself (`svc-studio-notify`) and, when
the chat window is the channel, hands the notice to `assist-api /hooks/studio`:
one CloudEvents 1.0 envelope in structured mode, signed in the Standard
Webhooks style with Studio's own key and the `webhook-id` equal to the id of
the event. Only what the receiving side reads.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from standins.flow_notify import body_of, signature

CONSOLE = "https://studio.example.org"
MEDIA_TYPE = "application/cloudevents+json"

__all__ = ["CONSOLE", "body_of", "event", "signature", "signed"]


def event(
    delivery: int,
    person: str,
    title: str,
    *,
    kind: str = "app_shared",
    app: str = "a1b2c3",
    link: str | None = None,
    console: str = CONSOLE,
) -> dict[str, Any]:
    return {
        "specversion": "1.0",
        "id": f"studio-notice-{delivery}",
        "source": f"{console}/apps/{app}",
        "type": "studio.notification",
        "time": datetime.now(UTC).isoformat(),
        "datacontenttype": "application/json",
        "data": {
            "kind": kind,
            "person": person,
            "title": title,
            "link": link if link is not None else f"{console}/apps/{app}/run",
        },
    }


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
