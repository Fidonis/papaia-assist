"""Capability check of the models behind the aliases (M-03, ASS-36-A3, PLT-41-A4).

Each declared alias gets one small probe per feature it needs: `tools` must
come back as a call of the probe function, `json_schema` as JSON in the
requested schema. A model that answers the probe without the feature is unfit,
and conversations with functions are locked; remembering and reminders by
buttons need no model and go on. An unreachable gateway decides nothing, and
neither does an answer the token limit cut off before the feature showed: the
state stays open and the probe is sent again after a minute. A known state is
checked again after ten minutes, so a model swapped behind an alias is seen
without a change to Assist.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import jsonschema

from app.models.client import ModelClient, ModelError
from app.models.gateway import NEEDS

UNFIT = "ASSIST-MODEL-UNFIT"
RETRY_S = 60.0
RECHECK_S = 600.0
# A ceiling, not a target: a model that reasons first spends tokens before the short answer.
PROBE_MAX_TOKENS = 1024
_PROBE_TOOL = {
    "type": "function",
    "function": {
        "name": "probe",
        "description": "Confirms that function calls work.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}
_PROBE_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}
# Operator text of the interface specification (UXA-P06), one per missing feature.
_UNFIT_TEXT = (
    "Das eingesetzte Modell kann {feature} nicht. Gespräche mit Funktionen sind gesperrt; "
    "Merken und Erinnern über Schaltflächen gehen weiter. Wählen Sie in den "
    "Modelleinstellungen ein Modell mit {feature}."
)
log = logging.getLogger("assist.model")


class _OpenError(Exception):
    """No answer that decides: gateway down, key refused, rate, budget, or cut off."""


@dataclass(frozen=True)
class Capability:
    state: str  # fit | unfit | unknown
    missing: tuple[tuple[str, str], ...] = ()  # (alias, feature)

    def status(self) -> dict[str, Any]:
        """What the administration sees; no content, no key."""
        features = sorted({f for _, f in self.missing})
        out: dict[str, Any] = {"state": self.state, "missing": [list(m) for m in self.missing]}
        if self.state == "unfit":
            out |= {
                "state": "Modell ungeeignet: " + ", ".join(features),
                "code": UNFIT,
                "message": " ".join(_UNFIT_TEXT.format(feature=f) for f in features),
            }
        return out


def _absent(msg: Mapping[str, Any], alias: str, feature: str) -> bool:
    """The answer lacks the feature: False, unless the token limit cut it off."""
    if msg.get("cut"):
        log.warning(
            "model capability open: %s, %s: the probe was cut off at %d tokens",
            alias,
            feature,
            PROBE_MAX_TOKENS,
        )
        raise _OpenError
    return False


async def _ask(client: ModelClient, alias: str, feature: str) -> bool:
    msg: dict[str, Any] = {}
    try:
        if feature == "tools":
            msg = await client.chat(
                alias,
                [
                    {"role": "system", "content": "Call the function probe."},
                    {"role": "user", "content": "Call probe now."},
                ],
                tools=[_PROBE_TOOL],
                tool_choice="auto",
                temperature=0,
                max_tokens=PROBE_MAX_TOKENS,
            )
            called = any(c["function"]["name"] == "probe" for c in msg["tool_calls"])
            return called or _absent(msg, alias, feature)
        msg = await client.chat(
            alias,
            [{"role": "user", "content": 'Answer with the JSON object {"ok": true}.'}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "probe", "schema": _PROBE_SCHEMA, "strict": True},
            },
            temperature=0,
            max_tokens=PROBE_MAX_TOKENS,
        )
        jsonschema.validate(json.loads(msg["content"] or ""), _PROBE_SCHEMA)
    except ModelError as exc:
        if exc.error_class == "contract_mismatch":
            return False  # the route refused the feature or answered outside the shape
        raise _OpenError from exc
    except (ValueError, jsonschema.ValidationError):
        return _absent(msg, alias, feature)
    return True


async def probe(client: ModelClient, needs: Mapping[str, frozenset[str]] = NEEDS) -> Capability:
    missing: list[tuple[str, str]] = []
    try:
        for alias in sorted(needs):
            for feature in sorted(needs[alias] & {"tools", "json_schema"}):
                if not await _ask(client, alias, feature):
                    missing.append((alias, feature))
    except _OpenError:
        # A feature already found missing stays missing.
        return Capability("unfit", tuple(missing)) if missing else Capability("unknown")
    return Capability("unfit", tuple(missing)) if missing else Capability("fit")


class CapabilityCheck:
    """The current capability, probed at the first need and again after its interval."""

    def __init__(
        self,
        client: ModelClient,
        *,
        needs: Mapping[str, frozenset[str]] = NEEDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client, self.needs, self.clock = client, needs, clock
        self.known = Capability("unknown")
        self.next_at: float | None = None

    async def current(self) -> Capability:
        now = self.clock()
        if self.next_at is not None and now < self.next_at:
            return self.known
        found = await probe(self.client, self.needs)
        if found != self.known:
            if found.state == "unfit":
                status = found.status()
                log.warning("%s. %s", status["state"], status["message"])
            else:
                log.info("model capability: %s", found.state)
        self.known = found
        self.next_at = now + (RETRY_S if found.state == "unknown" else RECHECK_S)
        return found
