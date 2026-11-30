"""Contract of the personal settings area over the existing settings (FA-77, ADR 0035).

A thin layer: the values stay where the page and the turns read them, and a
written group goes through `Installation.change_settings` like every other
change, so it is checked against the ceilings and journalled once.
"""

from __future__ import annotations

from typing import Any

from app.api.state import SETTING_VALUES, Installation, same
from app.core import personal_settings as ps
from app.core.levels import ACTION_TYPES, LevelError, validate_setting
from app.core.names import AssistantNameError, check_name

# (JSON pointer into the group, catalogue code of Assist, entry code of the contract)
Problem = tuple[str, str, str]
NAME_MAX = 24

# Contract codes of whole answers (contract 3.4), next to the Assist code in `code`.
CONTRACT_CODES = {
    "ASSIST-API-UNAUTHENTICATED": "unauthorized",
    "ASSIST-API-FORBIDDEN": "forbidden",
    "ASSIST-API-NOT-FOUND": "unknown_group",
    "ASSIST-API-INVALID": "malformed_request",
    "ASSIST-SETTINGS-IF-MATCH": "precondition_required",
    "ASSIST-SETTINGS-STALE": "stale",
    "ASSIST-SETTINGS-INVALID": "invalid",
    "ASSIST-SETTINGS-STEP-UP": "step_up_required",
}
CONTRACT_PATHS = ("/api/v1/me/personal-settings", "/api/v1/me/data/")


def contract_route(path: str) -> bool:
    return path == CONTRACT_PATHS[0] or path.startswith(
        (f"{CONTRACT_PATHS[0]}/", CONTRACT_PATHS[1])
    )


def view(state: Installation, person: str, group: str) -> dict[str, Any]:
    current = ps.values(group, state.settings_for(person))
    return {
        "values": current,
        "etag": ps.etag(group, current),
        "runtime": ps.runtime(group, state.ceilings, state.limits, state.group_mode),
    }


def read_all(state: Installation, person: str) -> dict[str, Any]:
    return {
        "contract": ps.CONTRACT,
        "groups": {g: view(state, person, g) for g in ps.GROUPS},
    }


def _types(allowed: tuple[object, ...] | list[object]) -> set[type]:
    return {type(a) for a in allowed}


def _key(state: Installation, key: str, value: object, offered: list[object] | None) -> Problem:
    """The problem with a value that does not fit, or empty codes."""
    pointer = f"/{key}"
    if key in ps.LEVEL_KEYS:
        if not isinstance(value, int) or isinstance(value, bool):
            return pointer, "ASSIST-API-INVALID", "wrong_type"
        try:
            validate_setting(ACTION_TYPES[ps.LEVEL_KEYS[key]], value, state.ceilings, state.limits)
        except LevelError as exc:
            return pointer, exc.code, "not_allowed"
        return pointer, "", ""
    if key == "assistant_name":
        if not isinstance(value, str):
            return pointer, "ASSIST-API-INVALID", "wrong_type"
        try:
            check_name(value, others=state.person_names)
        except AssistantNameError as exc:
            entry = "too_long" if len(value.strip()) > NAME_MAX else "not_allowed"
            return pointer, exc.code, entry
        return pointer, "", ""
    allowed = SETTING_VALUES[key]
    if allowed is not None and not same(value, allowed):
        entry = "wrong_type" if type(value) not in _types(allowed) else "not_an_option"
        return pointer, "ASSIST-API-INVALID", entry
    if offered is not None and not same(value, offered):
        return pointer, "ASSIST-SETTINGS-NOT-OFFERED", "not_an_option"
    return pointer, "", ""


def check(
    state: Installation, group: str, body: dict[str, Any]
) -> tuple[dict[str, Any], list[Problem]]:
    """The change for `change_settings`, or every field that does not fit."""
    keys = ps.GROUPS[group].keys
    offered = ps.option_values(ps.runtime(group, state.ceilings, state.limits, state.group_mode))
    problems: list[Problem] = [
        (f"/{k}", "ASSIST-SETTINGS-MISSING", "required") for k in keys if k not in body
    ]
    problems += [(f"/{k}", "ASSIST-SETTINGS-UNKNOWN", "unknown_key") for k in body if k not in keys]
    change: dict[str, Any] = {"levels": {}}
    for key in keys:
        if key not in body:
            continue
        problem = _key(state, key, body[key], offered.get(key))
        if problem[1]:
            problems.append(problem)
        elif key in ps.LEVEL_KEYS:
            change["levels"][ps.LEVEL_KEYS[key]] = body[key]
        else:
            change[key] = body[key]
    return change, problems
