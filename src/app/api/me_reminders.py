"""The collection `reminders` of the personal area (Me v2; ASS-18, ASS-20, ME-06, ME-48).

Mein Bereich lists, creates, changes, ends and renews the reminders of the
person here, on the same store the conversation and the due service use. The
card actions of d&a 2.7 map onto the operations of the contract:

| Operation | State of the reminder | Action |
|---|---|---|
| `update` | `geplant`, `verschoben` | Ändern: new time, text or repetition |
| `end` | `geplant`, `verschoben`, `angehalten` | Absagen |
| `end` | `faellig`, `zugestellt` | Erledigt |
| `renew` | `faellig`, `zugestellt` | In einer Stunde erneut |
| `renew` | `abgesagt` | Wiederherstellen |
| `delete` | every state | Löschen, with its jobs and deliveries |

The detailed state is the read-only field `status`; the item's `state` of the
contract is `active`, `ended` or `expired`.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core import reminders as rem
from app.core.clock import ClockError, to_utc
from app.core.reminders import Reminder

GROUP = "reminders"
MAX_DAYS = 366
EDITABLE = ("text", "due", "repeat")
READ_ONLY = ("status", "trigger", "delivered_at", "channel", "late", "caught_up")
_AT = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?")
_FORMS = ("none", "daily", "weekdays", "weekly", "monthly")
_ENDED = {"bestaetigt": "ended", "abgesagt": "ended", "verfallen": "expired"}
_OPERATIONS = {
    "geplant": ("update", "delete", "end"),
    "verschoben": ("update", "delete", "end"),
    "angehalten": ("delete", "end"),
    "faellig": ("delete", "end", "renew"),
    "zugestellt": ("delete", "end", "renew"),
    "abgesagt": ("delete", "renew"),
}


def wall_clock(moment: datetime, tz: str) -> dict[str, str]:
    local = moment.astimezone(ZoneInfo(tz))
    at = f"{local:%Y-%m-%dT%H:%M}" + (f":{local:%S}" if local.second else "")
    return {"at": at, "tz": tz}


def repeat_of(rule: str) -> dict[str, Any]:
    if rule.startswith("weekly:"):
        return {"form": "weekly", "weekdays": rule.removeprefix("weekly:").split(",")}
    if rule.startswith("monthly:"):
        return {"form": "monthly", "month_day": int(rule.removeprefix("monthly:"))}
    return {"form": rule}


def rule_of(value: object) -> str | None:
    """The stored repetition of a `recurrence` value, or None when it does not fit."""
    if not isinstance(value, dict) or not isinstance(value.get("form"), str):
        return None
    form = value["form"]
    extra = set(value) - {"form"}
    if form in ("none", "daily", "weekdays") and not extra:
        return str(form)
    if form == "weekly" and extra == {"weekdays"} and isinstance(value["weekdays"], list):
        days = value["weekdays"]
        if all(isinstance(d, str) for d in days):
            rule = "weekly:" + ",".join(days)
            return rule if rem.valid_rule(rule) else None
    if form == "monthly" and extra == {"month_day"}:
        day = value["month_day"]
        if isinstance(day, int) and not isinstance(day, bool):
            rule = f"monthly:{day}"
            return rule if rem.valid_rule(rule) else None
    return None


def operations_of(r: Reminder) -> list[str]:
    return list(_OPERATIONS.get(r.state, ("delete",)))


def action_of(r: Reminder, operation: str) -> str:
    """The card action behind a contract operation in the reminder's state."""
    if operation == "update":
        return "change"
    if operation == "end":
        return "cancel" if r.state in rem.ACTIONS["cancel"] else "done"
    return "snooze" if r.state in rem.ACTIONS["snooze"] else "restore"


def item_of(r: Reminder) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "text": r.text,
        "due": wall_clock(r.due_at, r.tz),
        "repeat": repeat_of(r.recurrence),
        "status": r.state,
        "trigger": r.trigger,
        "late": r.late,
        # Delivered after a restore for a due time before it (ASS-19-A3).
        "caught_up": r.caught_up,
    }
    if r.delivered_at is not None:
        fields["delivered_at"] = wall_clock(r.delivered_at, r.tz)
    if r.channel is not None:
        fields["channel"] = r.channel
    raw = json.dumps(["reminder", r.id, r.version, r.state], sort_keys=True)
    return {
        "id": r.id,
        "etag": '"' + hashlib.sha256(raw.encode()).hexdigest()[:40] + '"',
        "state": _ENDED.get(r.state, "active"),
        "fields": fields,
        "operations": operations_of(r),
    }


def collection_etag(items: list[dict[str, Any]]) -> str:
    raw = json.dumps(["reminders", [(i["id"], i["etag"]) for i in items]])
    return '"' + hashlib.sha256(raw.encode()).hexdigest()[:40] + '"'


def _due(value: object, now: datetime) -> tuple[datetime | None, dict[str, str] | None]:
    """The moment of a `datetime` value, or the field error."""
    bad = {"pointer": "/due", "code": "invalid_datetime"}
    if not isinstance(value, dict) or set(value) != {"at", "tz"}:
        return None, {"pointer": "/due", "code": "wrong_type"}
    at, tz = value["at"], value["tz"]
    if not isinstance(at, str) or not isinstance(tz, str):
        return None, {"pointer": "/due", "code": "wrong_type"}
    try:
        if len(tz) > 64 or tz != tz.strip():  # noqa: PLR2004 - the contract's bound
            raise ValueError(tz)
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return None, {"pointer": "/due/tz", "code": "unknown_time_zone"}
    parts = _AT.fullmatch(at)
    if parts is None:
        return None, bad
    try:
        y, mo, d, h, mi, sec = (int(p or 0) for p in parts.groups())
        local = datetime(y, mo, d, h, mi, sec)  # noqa: DTZ001 - a wall-clock time
        # A doubled hour (autumn) is its first occurrence; a skipped one is refused.
        moment = to_utc(local, zone, fold=0)
    except (ValueError, ClockError):
        return None, bad
    if moment <= now or moment > now + timedelta(days=MAX_DAYS):
        return None, bad
    return moment, None


def check(  # noqa: C901 - one check per field
    body: object, *, now: datetime, create: bool, recurring: bool
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The values of a create or update body, or its field errors (contract field codes)."""
    if not isinstance(body, dict):
        return {}, [{"pointer": "", "code": "wrong_type"}]
    errors = [
        {"pointer": f"/{k}", "code": "read_only" if k in READ_ONLY else "unknown_key"}
        for k in body
        if k not in EDITABLE
    ]
    out: dict[str, Any] = {}
    if "text" in body:
        text = body["text"]
        if not isinstance(text, str):
            errors.append({"pointer": "/text", "code": "wrong_type"})
        elif not text.strip():
            errors.append({"pointer": "/text", "code": "required"})
        elif len(text) > rem.TEXT_MAX:
            errors.append({"pointer": "/text", "code": "too_long"})
        elif not all(ch.isprintable() for ch in text):
            errors.append({"pointer": "/text", "code": "not_allowed"})
        else:
            out["text"] = text.strip()
    elif create:
        errors.append({"pointer": "/text", "code": "required"})
    if "due" in body:
        moment, error = _due(body["due"], now)
        if error is not None:
            errors.append(error)
        else:
            out["due"] = (moment, body["due"]["tz"])
    elif create:
        errors.append({"pointer": "/due", "code": "required"})
    if "repeat" in body:
        rule = rule_of(body["repeat"])
        if rule is None:
            errors.append({"pointer": "/repeat", "code": "invalid_recurrence"})
        elif rule != "none" and not recurring:
            errors.append(
                {
                    "pointer": "/repeat",
                    "code": "invalid_recurrence",
                    "module_code": "ASSIST-REMINDER-REPEAT",
                }
            )
        else:
            out["repeat"] = rule
    return out, errors
