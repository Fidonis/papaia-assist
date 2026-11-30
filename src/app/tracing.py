"""Spans without payload and one correlation id per case (AR-16).

A span records the operation name, the outcome status and the duration; it
never records bodies, names or parameters. The correlation id comes from the
channel message (header `X-Correlation-Id`) or is created, and is passed on
to every downstream call.
"""

from __future__ import annotations

import re
import uuid

HEADER = "X-Correlation-Id"
_VALID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def correlation_id(incoming: str | None) -> str:
    if incoming and _VALID.fullmatch(incoming):
        return incoming
    return uuid.uuid4().hex
