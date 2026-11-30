"""The due event from `assist-timer` to `assist-api` (F-ASS-14, W-15; ADR 0041).

Body exactly `{job_id, kind, due_at}`: no reminder id, no owner, no text. The
reminder and its owner are loaded from assist-db by the job id, never taken
from the event (ASS-14-A7, ISB-B26). Signed in the style of Standard Webhooks:
`webhook-id`, `webhook-timestamp`, `webhook-signature: v1,<base64 HMAC-SHA256>`
over `<id>.<timestamp>.<body>`; the window is 300 s each way.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime

from app.core.reminders import KINDS, Job

PATH = "/internal/due"
WINDOW_S = 300
BODY_MAX = 1024 * 1024
SECRET_MIN = 32
_JOB_ID = re.compile(r"[0-9a-f]{32}")
_WID = re.compile(r"[\x21-\x7e]{1,200}")
_FIELDS = frozenset({"job_id", "kind", "due_at"})


class DueError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def secret_of(text: str) -> bytes:
    """The shared secret of timer and assist-api: at least 32 characters."""
    if len(text) < SECRET_MIN or not text.isascii() or not text.isprintable():
        raise ValueError(f"at least {SECRET_MIN} printable ASCII characters are needed")
    return text.encode()


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def encode(job: Job) -> bytes:
    body = {"job_id": job.job_id, "kind": job.kind, "due_at": _stamp(job.due_at)}
    return json.dumps(body, separators=(",", ":")).encode()


def decode(body: bytes) -> Job:
    """The job of an event body, or `DueError` for anything but exactly the three fields."""
    try:
        data = json.loads(body)
    except ValueError:
        raise DueError("ASSIST-DUE-EVENT") from None
    if not isinstance(data, dict) or set(data) != _FIELDS:
        raise DueError("ASSIST-DUE-EVENT")
    job_id, kind, due = data["job_id"], data["kind"], data["due_at"]
    if not (isinstance(job_id, str) and _JOB_ID.fullmatch(job_id)) or kind not in KINDS:
        raise DueError("ASSIST-DUE-EVENT")
    if not isinstance(due, str) or len(due) != 20:  # noqa: PLR2004
        raise DueError("ASSIST-DUE-EVENT")
    try:
        at = datetime.strptime(due, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise DueError("ASSIST-DUE-EVENT") from None
    return Job(job_id, kind, at)


def _mac(secret: bytes, wid: str, stamp: str, body: bytes) -> bytes:
    return hmac.new(secret, f"{wid}.{stamp}.".encode() + body, hashlib.sha256).digest()


def sign(secret: bytes, body: bytes, *, now: float, webhook_id: str) -> dict[str, str]:
    stamp = str(int(now))
    mac = base64.b64encode(_mac(secret, webhook_id, stamp, body)).decode()
    return {
        "content-type": "application/json",
        "webhook-id": webhook_id,
        "webhook-timestamp": stamp,
        "webhook-signature": f"v1,{mac}",
    }


def verify(secret: bytes, headers: Mapping[str, str], body: bytes, *, now: float) -> str:
    """The webhook id of an event whose signature matches and whose time is near."""
    h = {k.lower(): v for k, v in headers.items()}
    wid, ts, given = h.get("webhook-id"), h.get("webhook-timestamp"), h.get("webhook-signature")
    if not (wid and _WID.fullmatch(wid) and ts and ts.isascii() and ts.isdigit() and given):
        raise DueError("ASSIST-DUE-SIGNATURE")
    expected = _mac(secret, wid, ts, body)
    ok = False
    for part in given.split():
        version, _, value = part.partition(",")
        try:
            raw = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            continue
        ok = (version == "v1" and hmac.compare_digest(raw, expected)) or ok
    if not ok:
        raise DueError("ASSIST-DUE-SIGNATURE")
    if abs(now - int(ts)) > WINDOW_S:
        raise DueError("ASSIST-DUE-WINDOW")
    return wid
