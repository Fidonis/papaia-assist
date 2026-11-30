"""Groups of the personal settings area of the platform (FA-77, DS-07, ADR 0035).

The area reads every group with its values, a version and what this module
narrows at runtime, and writes one whole group with the version it read. The
values stay in `assist.person_settings`; this module only maps them to groups
and checks them. The groups follow what a person can set today: the
assistant, the channels, approvals, memory and what is shared with other
assistants.

A group that touches the guarantee set (approval levels and the approval
path, memory, sharing) is sensitive: widening any value in it needs a sign-in
of at most five minutes. Narrowing never waits for one.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.core.levels import ACTION_TYPES, Ceilings, EffectClass, Limits, offered_levels

CONTRACT = 1
STEP_UP_MAX_AGE = 300
# A sign-in a little ahead of this clock still counts; one far ahead does not.
CLOCK_SKEW = 30

# Field names of the area are plain: `mail.mark` is offered as `mail_mark`.
LEVEL_KEYS = {
    name.replace(".", "_"): name
    for name, action in ACTION_TYPES.items()
    if action.effect not in (EffectClass.READ, EffectClass.FORBIDDEN)
}

# Order of the values that matter for widening: a higher rank does more.
_RANKS: dict[str, tuple[object, ...]] = {
    "approval_path": ("page", "chat"),
    "learning_mode": ("off", "ask", "silent"),
    "disclose_to_assistants": ("none", "free_busy", "details"),
}


@dataclass(frozen=True)
class Group:
    keys: tuple[str, ...]
    sensitive: bool


GROUPS: dict[str, Group] = {
    "assistant": Group(("assistant_name", "tone", "proactivity"), sensitive=False),
    "channels": Group(("group_mode", "attentive_mode"), sensitive=False),
    "approvals": Group(("approval_path", *LEVEL_KEYS), sensitive=True),
    "memory": Group(("learning_mode",), sensitive=True),
    "sharing": Group(("disclose_to_assistants",), sensitive=True),
}


def values(group: str, settings: Mapping[str, Any]) -> dict[str, Any]:
    """The values of one group out of the stored settings of the person."""
    levels = settings.get("levels", {})
    return {
        key: levels.get(LEVEL_KEYS[key], 0) if key in LEVEL_KEYS else settings.get(key)
        for key in GROUPS[group].keys
    }


def runtime(group: str, ceilings: Ceilings, limits: Limits, org_group_mode: str) -> dict[str, Any]:
    """What this installation narrows today; never more than the declaration.

    The contract carries every option as an object `{"value": ...}` with the
    value in its declared type: levels as integers, the attentive mode as a
    boolean. The declared titles stay in the declaration of the core.
    """
    options: dict[str, list[object]] = {}
    if group == "approvals":
        for key, name in LEVEL_KEYS.items():
            options[key] = list(offered_levels(ACTION_TYPES[name], ceilings, limits))
    if group == "channels":
        # The attentive mode needs the organisation's release first (DS-07).
        released = org_group_mode == "attentive"
        options["group_mode"] = ["addressed_only", "attentive"] if released else ["addressed_only"]
        options["attentive_mode"] = [False, True] if released else [False]
    if not options:
        return {}
    return {"options": {k: [{"value": v} for v in vs] for k, vs in options.items()}}


def option_values(runtime_answer: Mapping[str, Any]) -> dict[str, list[object]]:
    """The bare values of the runtime options, per key, for the checks."""
    return {
        key: [o["value"] for o in opts] for key, opts in runtime_answer.get("options", {}).items()
    }


# Titles of what `assist.export_person` returns, per table (DS-08). The area
# shows titles, never table names; a table added later without a title here is
# shown under OTHER_TITLE until it gets one.
CATEGORY_TITLES: Mapping[str, Mapping[str, str]] = {
    "audit_outbox": {"de": "Ausstehende Protokollzeilen", "en": "Pending audit rows"},
    "audit_outbox_state": {"de": "Zähler der Protokollzeilen", "en": "Counter of audit rows"},
    "cases": {"de": "Vorgänge", "en": "Cases"},
    "delegations": {"de": "Vollmachten", "en": "Delegations"},
    "flow_notices": {
        "de": "Hinweise aus Abläufen und Studio",
        "en": "Notices from workflows and Studio",
    },
    "governance": {"de": "Protokoll der Aktionen", "en": "Log of actions"},
    "erasure_proofs": {"de": "Löschnachweise", "en": "Proofs of erasure"},
    "erasure_state": {"de": "Stand des Löschjournals", "en": "Position of the erasure journal"},
    "grant_revocations": {"de": "Widerrufene Berechtigungen", "en": "Revoked grants"},
    "inbox": {"de": "Eingang von Assistant", "en": "Inbox of the assistant"},
    "inlet_seen": {"de": "Angenommene Fälligkeitsereignisse", "en": "Taken due events"},
    "channel_tests": {"de": "Zählung der Testnachrichten", "en": "Count of test messages"},
    "mandates": {"de": "Aufträge an Assistant", "en": "Mandates of the assistant"},
    "memory_deletions": {"de": "Vergessene Einträge", "en": "Forgotten entries"},
    "memory_entries": {"de": "Gedächtnis von Assistant", "en": "Memory of the assistant"},
    "memory_entry_owners": {"de": "Eigentum der Einträge", "en": "Owners of the entries"},
    "memory_log": {"de": "Vorgänge im Gedächtnis", "en": "Operations on the memory"},
    "memory_source_marks": {
        "de": "Verweise auf gezeigte Quellen",
        "en": "References to sources shown",
    },
    "occasion_seen": {
        "de": "Bereits gemeldete Dokumente",
        "en": "Documents already reported",
    },
    "occasions": {"de": "Erinnerungen bei Eingang", "en": "Reminders on arrival"},
    "person_leavers": {"de": "Deaktivierung des Kontos", "en": "Deactivation of the account"},
    "person_settings": {"de": "Einstellungen", "en": "Settings"},
    "persons": {"de": "Eintrag im Personenregister", "en": "Entry in the register of persons"},
    "reminder_deliveries": {"de": "Zustellungen von Erinnerungen", "en": "Reminder deliveries"},
    "reminders": {"de": "Erinnerungen", "en": "Reminders"},
    "room_asks": {"de": "Offene Fragen in Räumen", "en": "Open questions in rooms"},
    "room_checks": {"de": "Rechteprüfungen in Räumen", "en": "Rights checks in rooms"},
    "room_mail_claims": {"de": "Versandbelege von Raum-Hinweisen", "en": "Sent room notices"},
    "room_members": {"de": "Mitgliedschaften in Räumen", "en": "Room memberships"},
    "room_memory": {"de": "Gedächtnis von Räumen", "en": "Room memory"},
    "room_reminders": {"de": "Raum-Erinnerungen", "en": "Room reminders"},
    "room_messages": {"de": "Nachrichten in Räumen", "en": "Messages in rooms"},
    "room_mutes": {"de": "Stummgeschaltete Räume", "en": "Muted rooms"},
    "room_notices": {
        "de": "Hinweise auf Zurückgehaltenes in Räumen",
        "en": "Notes on withheld content in rooms",
    },
    "room_reads": {"de": "Lesestand in Räumen", "en": "Reading position in rooms"},
    "rooms": {"de": "Räume", "en": "Rooms"},
    "sealed_grants": {"de": "Hinterlegte Berechtigungen", "en": "Stored grants"},
    "stops": {"de": "Nothalte", "en": "Emergency stops"},
    "tool_off": {"de": "Abgeschaltete Werkzeuge", "en": "Tools switched off"},
    "tool_persons": {"de": "Werkzeuge für Personen", "en": "Tools for persons"},
    "tool_releases": {"de": "Freigegebene Werkzeuge", "en": "Released tools"},
    "timer_jobs": {"de": "Fälligkeiten von Erinnerungen", "en": "Due times of reminders"},
    "tool_usage": {"de": "Nutzung von Werkzeugen", "en": "Use of tools"},
    "usage_daily": {"de": "Nutzungssummen", "en": "Usage sums"},
    "usage_seen": {"de": "Zählmarken der Nutzung", "en": "Usage count marks"},
    "web_chat_lines": {"de": "Nachrichten im Webchat", "en": "Messages in the web chat"},
    "web_chat_waiting": {
        "de": "Wartende Nachrichten im Webchat",
        "en": "Waiting web chat messages",
    },
    "web_sessions": {"de": "Anmeldesitzungen der Seiten", "en": "Sign-in sessions of the pages"},
    "workflow_drafts": {"de": "Entwürfe von Abläufen", "en": "Drafts of workflows"},
    "workflow_releases": {"de": "Freigegebene Abläufe", "en": "Released workflows"},
}
OTHER_TITLE: Mapping[str, str] = {"de": "Weitere Daten", "en": "Further data"}
ERASURE = "request"


def summary_categories(tables: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Categories with a title and a count, never content, sorted by id."""
    return [
        {
            "id": name,
            "title": dict(CATEGORY_TITLES.get(name, OTHER_TITLE)),
            "count": len(rows) if isinstance(rows, list) else 0,
        }
        for name, rows in sorted(tables.items())
    ]


def all_values(settings: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for g in GROUPS for k, v in values(g, settings).items()}


def sensitive_values(settings: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for g, d in GROUPS.items() if d.sensitive for k, v in values(g, settings).items()}


def etag(group: str, current: Mapping[str, Any]) -> str:
    canonical = json.dumps({"group": group, "values": current}, sort_keys=True)
    return '"' + hashlib.sha256(canonical.encode()).hexdigest()[:32] + '"'


def _rank(key: str, value: object) -> int:
    if key in LEVEL_KEYS:
        return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0
    order = _RANKS.get(key)
    return order.index(value) if order is not None and value in order else 0


def widens(before: Mapping[str, Any], after: Mapping[str, Any]) -> bool:
    """Whether any value moves towards more effect."""
    return any(_rank(k, v) > _rank(k, before.get(k)) for k, v in after.items())


def fresh(auth_time: int | None, *, now: float) -> bool:
    """A sign-in of at most five minutes ago (`auth_time` of the token)."""
    if auth_time is None:
        return False
    return -CLOCK_SKEW <= now - auth_time <= STEP_UP_MAX_AGE


def area_url(address: str) -> str:
    """The address of the personal settings area for the link on the page."""
    address = address.strip()
    if not address:
        return ""
    parts = urlsplit(address)
    if parts.scheme not in ("https", "http") or not parts.hostname or "@" in parts.netloc:
        raise ValueError("an http or https address with a host and without a user is needed")
    return address
