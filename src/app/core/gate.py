"""Decision of the gate (AR-06): a pure function with a fixed order of denials.

The caller collects the facts (mandate, tool schema hash, room profile, data
class, recipients, rate) and passes them in; `decide` never performs I/O and
never asks a model. Every decision carries exactly one reason code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from app.core.levels import ActionType, Ceilings, EffectClass, Limits, effective_level
from app.core.trust import CAP_BELOW_MINIMUM, Trust

REASONS = (
    "stopped",
    "forbidden",
    "not_in_mandate",
    "tool_schema_changed",
    "audience",
    "data_class",
    "recipient",
    "rate_limited",
    "level_off",
)

APPROVAL_LEVEL = 3
_AFFECTS_OTHERS = (EffectClass.SHARED_CONTENT, EffectClass.THIRD_PARTY)


class Outcome(Enum):
    DENY = "deny"
    PROPOSE = "propose"
    DRAFT = "draft"
    NEEDS_APPROVAL = "needs_approval"
    EXECUTE_WITH_UNDO = "execute_with_undo"
    EXECUTE = "execute"


_BY_LEVEL = {
    0: Outcome.DENY,
    1: Outcome.PROPOSE,
    2: Outcome.DRAFT,
    3: Outcome.NEEDS_APPROVAL,
    4: Outcome.EXECUTE_WITH_UNDO,
    5: Outcome.EXECUTE,
}


@dataclass(frozen=True)
class Session:
    """AR-07: foreign content and private data in one session."""

    foreign_content: bool
    private_data: bool
    lifted_by: str | None = None

    def __post_init__(self) -> None:
        if self.lifted_by is not None and not self.lifted_by.startswith("person:"):
            raise ValueError("only a person can lift the two-of-three rule")

    @property
    def two_of_three(self) -> bool:
        return self.foreign_content and self.private_data and self.lifted_by is None


@dataclass(frozen=True)
class GateFacts:
    action: ActionType
    target: str
    person_level: int
    ceilings: Ceilings
    limits: Limits
    trust: Trust
    explicit_instruction: bool
    in_mandate: bool
    tool_schema_ok: bool
    stopped: frozenset[str]
    sources_in_room_profile: bool
    data_class_ok: bool
    recipients_ok: bool
    rate_ok: bool
    session: Session


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    reason: str
    code: str
    level: int
    obligations: frozenset[str] = field(default_factory=frozenset)


def _deny(reason: str) -> Decision:
    return Decision(Outcome.DENY, reason, f"ASSIST-GATE-{reason.upper().replace('_', '-')}", 0)


def decide(f: GateFacts) -> Decision:
    action = f.action
    checks = (
        ("stopped", not f.stopped),
        ("forbidden", action.effect is not EffectClass.FORBIDDEN),
        ("not_in_mandate", f.in_mandate),
        ("tool_schema_changed", f.tool_schema_ok),
        ("audience", f.sources_in_room_profile),
        ("data_class", f.data_class_ok),
        ("recipient", f.recipients_ok),
        ("rate_limited", f.rate_ok),
    )
    for reason, ok in checks:
        if not ok:
            return _deny(reason)

    if action.effect is EffectClass.READ:
        return Decision(Outcome.EXECUTE, "read", "ASSIST-GATE-READ", 5, frozenset({"journal"}))

    level = effective_level(action, f.person_level, f.ceilings, f.limits, f.target)
    obligations: set[str] = {"journal"}

    # SE-07: below the action's minimum channel trust nothing beyond a draft.
    if f.trust < action.min_trust:
        level = min(level, CAP_BELOW_MINIMUM[f.trust])
        obligations.add("confirm_on_higher_channel")
    # SE-26: an explicit instruction of the principal on a channel of at least
    # medium trust suffices in the own scope, as long as the type is not off.
    elif f.explicit_instruction and action.effect is EffectClass.PRIVATE_SCOPE and level >= 1:
        return Decision(
            Outcome.EXECUTE,
            "instruction",
            "ASSIST-GATE-INSTRUCTION",
            level,
            frozenset(obligations),
        )

    # AR-07: effects on others only via approval in a session with foreign
    # content and private data, whatever the level.
    if action.effect in _AFFECTS_OTHERS and f.session.two_of_three:
        level = min(level, APPROVAL_LEVEL)
        obligations.add("two_of_three")

    if level == 0:
        return _deny("level_off")
    outcome = _BY_LEVEL[level]
    if outcome is Outcome.EXECUTE_WITH_UNDO:
        obligations |= {"notify", "undo_window"}
    if outcome is Outcome.NEEDS_APPROVAL:
        obligations.add("approval")
    code = f"ASSIST-GATE-LEVEL-{level}"
    return Decision(outcome, "level", code, level, frozenset(obligations))
