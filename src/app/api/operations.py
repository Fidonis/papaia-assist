"""The operation table: one row per operation, shared by REST, CLI and pages (AR-15, FA-70).

CI compares this table with the OpenAPI document and with the CLI commands.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Operation:
    name: str
    method: str
    path: str
    role: str  # assist-admin | assist-member
    cli: str


OPERATIONS = (
    Operation(
        "installation_show", "GET", "/api/v1/installation", "assist-admin", "installation show"
    ),
    Operation("assistants_list", "GET", "/api/v1/assistants", "assist-admin", "assistants list"),
    Operation(
        "assistants_create", "POST", "/api/v1/assistants", "assist-admin", "assistants create"
    ),
    Operation(
        "assistants_show",
        "GET",
        "/api/v1/assistants/{assistant_id}",
        "assist-admin",
        "assistants show",
    ),
    Operation("stops_list", "GET", "/api/v1/stops", "assist-admin", "stops list"),
    Operation("stops_set", "POST", "/api/v1/stops", "assist-admin", "stops set"),
    Operation(
        "stops_lift", "DELETE", "/api/v1/stops/{scope}/{value}", "assist-admin", "stops lift"
    ),
    # The person's stop of her own assistant (F-ASS-29, ASS-34-A4).
    Operation("own_stop_show", "GET", "/api/v1/me/stop", "assist-member", "mystop show"),
    Operation("own_stop_set", "POST", "/api/v1/me/stop", "assist-member", "mystop set"),
    Operation("own_stop_lift", "DELETE", "/api/v1/me/stop", "assist-member", "mystop lift"),
    Operation(
        "governance_verify", "GET", "/api/v1/governance/verify", "assist-admin", "governance verify"
    ),
    # Usage only as sums over at least five persons (ASS-37, ADR 0056).
    Operation("usage_report", "GET", "/api/v1/usage", "assist-admin", "usage show"),
    Operation("settings_show", "GET", "/api/v1/me/settings", "assist-member", "settings show"),
    Operation("settings_change", "PATCH", "/api/v1/me/settings", "assist-member", "settings set"),
    Operation(
        "settings_profile",
        "POST",
        "/api/v1/me/settings/profile",
        "assist-member",
        "settings profile",
    ),
    # Contract of the personal settings area of the platform (ADR 0035).
    Operation(
        "personal_settings_show",
        "GET",
        "/api/v1/me/personal-settings",
        "assist-member",
        "personal show",
    ),
    Operation(
        "personal_settings_set",
        "PUT",
        "/api/v1/me/personal-settings/{group}",
        "assist-member",
        "personal set",
    ),
    Operation("data_summary", "GET", "/api/v1/me/data/summary", "assist-member", "data summary"),
    Operation("data_export", "GET", "/api/v1/me/data/export", "assist-member", "data export"),
    # Reminders by time (ADR 0041): the card before saving, then saving.
    Operation(
        "reminders_propose",
        "POST",
        "/api/v1/me/reminders/proposal",
        "assist-member",
        "reminders propose",
    ),
    Operation(
        "reminders_create", "POST", "/api/v1/me/reminders", "assist-member", "reminders create"
    ),
    # Reminders on an occasion in the archive (ADR 0047): the card with the
    # checked condition before saving, then saving.
    Operation(
        "reminders_occasion_propose",
        "POST",
        "/api/v1/me/reminders/occasion/proposal",
        "assist-member",
        "reminders occasion-propose",
    ),
    Operation(
        "reminders_occasion_create",
        "POST",
        "/api/v1/me/reminders/occasion",
        "assist-member",
        "reminders occasion-create",
    ),
    # A rule on the end of a Flow run (ADR 0066): saved after its card, no check job.
    Operation(
        "reminders_run_create",
        "POST",
        "/api/v1/me/reminders/run",
        "assist-member",
        "reminders run-create",
    ),
    # Managing them (ASS-18): the list, and one action of a card on one reminder.
    Operation("reminders_list", "GET", "/api/v1/me/reminders", "assist-member", "reminders list"),
    Operation(
        "reminders_act",
        "POST",
        "/api/v1/me/reminders/{reminder_id}/{action}",
        "assist-member",
        "reminders act",
    ),
    # Delegations held by assist-gate (ADR 0039).
    Operation(
        "delegations_list", "GET", "/api/v1/me/delegations", "assist-member", "delegations list"
    ),
    Operation(
        "delegations_revoke",
        "DELETE",
        "/api/v1/me/delegations/{delegation_id}/{purpose}",
        "assist-member",
        "delegations revoke",
    ),
)

BY_NAME = {o.name: o for o in OPERATIONS}
