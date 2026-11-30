"""Why the assistant did or left something (FA-78).

Names the one setting or rule that decided the outcome: a denial reason, the
channel trust, the two-of-three rule, the organisation's ceiling, the limits
without Flow or without a fit model, or the person's own level.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.gate import Decision, GateFacts, Outcome
from app.core.levels import WITHOUT_FIT_MODEL, WITHOUT_FLOW, EffectClass, effective_level

_DENIAL_SETTING = {
    "stopped": "stop",
    "forbidden": "rule:forbidden",
    "not_in_mandate": "mandate",
    "tool_schema_changed": "mandate:tool",
    "audience": "room_profile",
    "data_class": "data_class",
    "recipient": "mandate:recipients",
    "rate_limited": "limit:rate",
    "level_off": "level",
}


@dataclass(frozen=True)
class Explanation:
    setting: str
    code: str
    values: dict[str, str] = field(default_factory=dict)


def explain(d: Decision, f: GateFacts) -> Explanation:
    a = f.action
    if d.outcome is Outcome.DENY:
        setting = _DENIAL_SETTING[d.reason]
        if d.reason == "level_off":
            setting = f"level:{a.name}"
        return Explanation(setting, d.code, {"action": a.name})
    if d.reason == "read":
        return Explanation("rule:read", d.code, {"action": a.name})
    if "confirm_on_higher_channel" in d.obligations:
        return Explanation("trust:channel", "ASSIST-EXPLAIN-TRUST", {"action": a.name})
    uncapped = effective_level(a, f.person_level, f.ceilings, f.limits, f.target)
    if "two_of_three" in d.obligations and d.level < uncapped:
        return Explanation("rule:two_of_three", "ASSIST-EXPLAIN-TWO-OF-THREE", {"action": a.name})
    values = {"action": a.name, "level": str(d.level)}
    if d.level < f.person_level:
        ceiling = f.ceilings.for_class(a.effect, f.target)
        if d.level == ceiling:
            return Explanation(f"ceiling:{a.effect.value}", "ASSIST-EXPLAIN-CEILING", values)
        if not f.limits.flow and d.level == WITHOUT_FLOW:
            return Explanation("limit:flow", "ASSIST-EXPLAIN-WITHOUT-FLOW", values)
        if not f.limits.model_fit and d.level == WITHOUT_FIT_MODEL:
            return Explanation("limit:model", "ASSIST-EXPLAIN-MODEL-FIT", values)
    if d.reason == "instruction" and a.effect is EffectClass.PRIVATE_SCOPE:
        return Explanation("instruction", d.code, values)
    return Explanation(f"level:{a.name}", "ASSIST-EXPLAIN-PERSONAL-LEVEL", values)
