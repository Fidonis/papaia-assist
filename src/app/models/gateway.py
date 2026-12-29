"""The model gateway of the platform: aliases, request features, error classes (M-01, M-03).

Assist reaches models only through LiteLLM, by the platform's aliases, with
the module key the core makes for it. Which aliases and features it uses is
its declared model need (`exposes[].models.needs` in `papaia-app.yaml`); a
request is checked against it before it leaves, so nothing the gateway does
not unify across providers (and no person reference) is ever sent. An answer
is read only through its status and its structured fields `error.type` and
`error.code`, never through words in a text.

Every request names its data class in the header `x-papaia-data-class`; the
gateway refuses one above the class of its route or above the class the module
declared (`max_class` of its needs), and answers a refusal with its code in
`x-papaia-error-code` (LiteLLM keeps it in `error.provider_specific_fields`
too, and sets `error.code` to the status).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from app.core.content import DataClass

CHAT = "papaia-chat"  # planner and functions
STRUCTURED = "papaia-structured"  # reader, intent, block list
# The declared needs: alias -> features (the same as in papaia-app.yaml).
NEEDS: Mapping[str, frozenset[str]] = MappingProxyType(
    {CHAT: frozenset({"chat", "tools"}), STRUCTURED: frozenset({"chat", "json_schema"})}
)
ALIAS = re.compile(r"papaia-[a-z0-9-]{1,40}")
# The class declared for both aliases (`max_class` of the needs): the top of the
# range `PAPAIA_ASSIST_MODEL_MAX_CLASS` may take; no ceiling rises above it.
DECLARED_MAX_CLASS = "confidential"
CLASS_HEADER = "x-papaia-data-class"
# Asks the gateway to add what the company keeps, up to the class above (ADR 0072).
MEMORY_HEADER = "x-papaia-memory"
ERROR_HEADER = "x-papaia-error-code"
# The fixed notice of a model route without a valid class (ASS-36-A1), here or at the gateway.
ROUTE_CLASS_CODE = "ASSIST-MODEL-ROUTE-CLASS"
_GATEWAY_CODE = re.compile(r"[a-z_]{1,40}")

# Request fields besides model and messages that LiteLLM unifies (M-03).
_FIELDS = frozenset(
    {"temperature", "top_p", "max_tokens", "stop", "stream", "tools", "tool_choice",
     "response_format", "n"}
)  # fmt: skip
_ROLES = frozenset({"system", "user", "assistant", "tool"})
_FORMAT_FEATURE = {"json_schema": "json_schema", "json_object": "json_object"}

# The platform's scale of data classes (kit `data-classes.json`), in order.
SCALE = (
    "public",
    "internal",
    "partner_contact",
    "personal",
    "employee",
    "confidential",
    "special",
    "professional_secret",
)
# Assist's own scale has four steps. A ceiling maps to the highest step whose
# every class of the platform scale is at or below the ceiling, so it never
# lets a higher class pass: `personal` keeps out what Assist calls confidential.
_CEILING_ON_ASSIST = MappingProxyType(
    {
        "public": DataClass.PUBLIC,
        "internal": DataClass.INTERNAL,
        "partner_contact": DataClass.INTERNAL,
        "personal": DataClass.INTERNAL,
        "employee": DataClass.INTERNAL,
        "confidential": DataClass.CONFIDENTIAL,
        "special": DataClass.CONFIDENTIAL,
        "professional_secret": DataClass.RESTRICTED,
    }
)
# A step of the assistant's scale on the platform scale: the highest class the
# step lets through, which is never above the ceiling it was rounded down from.
_ASSIST_ON_PLATFORM = MappingProxyType(
    {
        DataClass.PUBLIC: "public",
        DataClass.INTERNAL: "internal",
        DataClass.CONFIDENTIAL: "confidential",
        DataClass.RESTRICTED: "professional_secret",
    }
)
CEILING_INVALID = (
    "Modellklassen-Obergrenze fehlt oder ist ungültig. Assistant startet nicht. Setzen Sie "
    "`ASSIST_MODEL_MAX_CLASS` nach Betriebshandbuch und starten Sie neu."
)
TIMEOUT_S = 30.0
_TIMEOUT_RANGE = (5.0, 600.0)


class ModelError(RuntimeError):
    """A model call that did not give a usable answer: code of the module, class of the kit."""

    def __init__(self, message: str, code: str, error_class: str = "upstream_unavailable") -> None:
        super().__init__(message)
        self.code = code
        self.error_class = error_class


def _refuse(why: str) -> ModelError:
    return ModelError(f"request refused: {why}", "ASSIST-MODEL-REQUEST", "contract_mismatch")


def check_request(
    alias: str,
    messages: Sequence[object],
    extra: Mapping[str, Any],
    needs: Mapping[str, frozenset[str]] = NEEDS,
) -> None:
    """Refuse a request beyond the declared needs before it leaves the module.

    The reasons name fields, never content.
    """
    features = needs.get(alias)
    if features is None:
        raise _refuse("the model is no declared alias")
    if unknown := sorted(set(extra) - _FIELDS):
        raise _refuse(f"field {unknown[0][:40]!r} is not allowed")
    if "n" in extra and extra["n"] != 1:
        raise _refuse("n must be 1")
    if "tools" in extra and "tools" not in features:
        raise _refuse(f"{alias} does not declare tools")
    if extra.get("tool_choice", "auto") not in ("auto", "none"):
        raise _refuse("tool_choice is auto or none")
    if extra.get("stream", False) is not False and "stream" not in features:
        raise _refuse(f"{alias} does not declare stream")
    fmt = extra.get("response_format")
    if fmt is not None:
        kind = fmt.get("type") if isinstance(fmt, Mapping) else None
        if kind not in _FORMAT_FEATURE or _FORMAT_FEATURE[kind] not in features:
            raise _refuse(f"{alias} does not declare this response_format")
    for m in messages:
        if not isinstance(m, Mapping) or m.get("role") not in _ROLES:
            raise _refuse("a message has no allowed role")
        content = m.get("content")
        calls = m.get("role") == "assistant" and "tool_calls" in m
        if not isinstance(content, str) and not (calls and content is None):
            raise _refuse("message content is a string")


def _gateway_code(body: object, headers: Mapping[str, str] | None) -> str:
    """The code of a refusal of the gateway's class guard, or "" when it names none.

    The header first, then the code LiteLLM keeps for the guard, then the plain
    body of the platform contract. Only a short lowercase word counts.
    """
    error = body.get("error") if isinstance(body, Mapping) else None
    fields = error if isinstance(error, Mapping) else {}
    kept = fields.get("provider_specific_fields")
    inner = kept.get("error") if isinstance(kept, Mapping) else None
    candidates = (
        (headers or {}).get(ERROR_HEADER),
        inner.get("code") if isinstance(inner, Mapping) else None,
        fields.get("code"),
    )
    for value in candidates:
        if isinstance(value, str) and _GATEWAY_CODE.fullmatch(value):
            return value
    return ""


def class_exceeded(why: str) -> ModelError:
    return ModelError(f"data class too high: {why}", "ASSIST-MODEL-DATA-CLASS", "class_exceeded")


def class_invalid(why: str) -> ModelError:
    return ModelError(f"data class invalid: {why}", "ASSIST-MODEL-REQUEST", "invalid_input")


def classify(status: int, body: object, headers: Mapping[str, str] | None = None) -> ModelError:
    """The error of an answer other than 200, from status, codes and structured fields only."""
    error = body.get("error") if isinstance(body, Mapping) else None
    fields = error if isinstance(error, Mapping) else {}
    kinds = {str(fields.get(k)) for k in ("type", "code") if isinstance(fields.get(k), str | int)}
    if "budget_exceeded" in kinds:
        return ModelError(
            "the model budget of this module is used up", "ASSIST-MODEL-BUDGET", "budget_exceeded"
        )
    if status == 401:  # noqa: PLR2004
        return ModelError(
            f"the gateway refused the module key ({status})", "ASSIST-MODEL-KEY", "unauthenticated"
        )
    code = _gateway_code(body, headers)
    if code == "class_exceeded":
        return class_exceeded("the gateway refused the request above its route")
    if code == "invalid_data_class":
        return class_invalid("the gateway refused the class header")
    if code == "route_class_unknown":
        # Like a route the catalog gives no class: not usable now, no other route tried.
        return ModelError(
            "the gateway knows no class for this model route",
            ROUTE_CLASS_CODE,
            "upstream_unavailable",
        )
    if status == 403:  # noqa: PLR2004
        return ModelError(
            f"the gateway refused the module key ({status})", "ASSIST-MODEL-KEY", "unauthenticated"
        )
    if status == 429:  # noqa: PLR2004
        return ModelError("too many model requests", "ASSIST-MODEL-RATE", "rate_limited")
    if status >= 500:  # noqa: PLR2004
        return ModelError(f"the gateway answered {status}", "ASSIST-MODEL-UNREACHABLE")
    return ModelError(
        f"the model refused the request ({status})", "ASSIST-MODEL-FAILED", "contract_mismatch"
    )


def _invalid(why: str) -> ModelError:
    return ModelError(f"unusable answer: {why}", "ASSIST-MODEL-INVALID", "contract_mismatch")


def _call(raw: object) -> dict[str, Any]:
    fn = raw.get("function") if isinstance(raw, Mapping) else None
    if (
        not isinstance(raw, Mapping)
        or not isinstance(raw.get("id"), str)
        or raw.get("type", "function") != "function"
        or not isinstance(fn, Mapping)
        or not isinstance(fn.get("name"), str)
        or not isinstance(fn.get("arguments"), str)
    ):
        raise _invalid("a tool call is not {id, function: {name, arguments}}")
    return {
        "id": raw["id"],
        "type": "function",
        "function": {"name": fn["name"], "arguments": fn["arguments"]},
    }


def message_of(body: object) -> dict[str, Any]:
    """`choices[0].message` reduced to `content` and `tool_calls`, the unified fields.

    `cut` is there, and true, only when the token limit ended the answer.
    """
    choices = body.get("choices") if isinstance(body, Mapping) else None
    first = choices[0] if isinstance(choices, list) and choices else None
    msg = first.get("message") if isinstance(first, Mapping) else None
    if not isinstance(msg, Mapping):
        raise _invalid("no choices[0].message")
    content = msg.get("content")
    if content is not None and not isinstance(content, str):
        raise _invalid("content is not a string")
    calls = msg.get("tool_calls") or []
    if not isinstance(calls, list):
        raise _invalid("tool_calls is not a list")
    out: dict[str, Any] = {"content": content, "tool_calls": [_call(c) for c in calls]}
    if isinstance(first, Mapping) and first.get("finish_reason") == "length":
        out["cut"] = True
    return out


def alias_from_env(given: str | None, name: str, default: str, feature: str) -> str:
    """The alias in setting `name` (`given`): only a declared one with the feature it needs."""
    value = given or default
    if feature not in NEEDS.get(value, frozenset()):
        raise SystemExit(
            f"{name}: {value[:40]!r} is no declared alias of the model gateway with {feature}"
            f" (use {default})"
        )
    return value


def on_assist(value: str) -> DataClass:
    """A class of the platform scale as a ceiling on the assistant's scale, rounded down."""
    return _CEILING_ON_ASSIST[value]


def on_platform(ceiling: DataClass) -> str:
    """A step of the assistant's scale as the value of the class header (platform scale)."""
    return _ASSIST_ON_PLATFORM[ceiling]


def env_class(env: Mapping[str, str]) -> str:
    """`ASSIST_MODEL_MAX_CLASS` as a class of the platform scale; missing or invalid stops."""
    value = env.get("ASSIST_MODEL_MAX_CLASS") or ""
    if value not in _CEILING_ON_ASSIST:
        raise SystemExit(CEILING_INVALID)
    return value


def ceiling_from_env(env: Mapping[str, str]) -> DataClass:
    """`ASSIST_MODEL_MAX_CLASS` on the assistant's scale; missing or invalid stops the start.

    It can only lower the class the platform catalog names for an alias
    (`app.models.routes`), never raise it.
    """
    return on_assist(env_class(env))


def timeout_from_env(env: Mapping[str, str]) -> float:
    """Time limit of a model call; past it the call is `upstream_unavailable`."""
    raw = env.get("ASSIST_MODEL_TIMEOUT_S") or str(TIMEOUT_S)
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    low, high = _TIMEOUT_RANGE
    if not low <= value <= high:
        raise SystemExit(f"ASSIST_MODEL_TIMEOUT_S: seconds from {low:g} to {high:g}")
    return value
