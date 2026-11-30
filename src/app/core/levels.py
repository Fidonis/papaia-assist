"""Levels, effect classes and ceilings (SE-20, SE-21, SE-25).

Level semantics (SE-20): 0 off, 1 propose in the conversation, 2 draft in the
target system, 3 execute after approval, 4 execute with notice and undo window,
5 autonomous. The level a person sets is bounded by the organisation's ceiling
per effect class and target, by the class maximum, by whether Flow is
installed (above 2) and by whether the model passed the fitness check (from 4).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType

from app.core.trust import Trust

MAX_LEVEL = 5
WITHOUT_FLOW = 2
WITHOUT_FIT_MODEL = 3
CHECKED_PASSAGE_MAX = 4


class EffectClass(Enum):
    READ = "read"
    PRIVATE_SCOPE = "private_scope"
    OWN_ROOM_REPLY = "own_room_reply"
    SHARED_CONTENT = "shared_content"
    THIRD_PARTY = "third_party"
    FORBIDDEN = "forbidden"

    @property
    def max_level(self) -> int:
        return _CLASS_MAX[self]


_CLASS_MAX = {
    EffectClass.READ: 5,
    EffectClass.PRIVATE_SCOPE: 5,
    EffectClass.OWN_ROOM_REPLY: 5,
    EffectClass.SHARED_CONTENT: 3,
    EffectClass.THIRD_PARTY: 3,
    EffectClass.FORBIDDEN: 0,
}


@dataclass(frozen=True)
class ActionType:
    name: str
    effect: EffectClass
    min_trust: Trust = Trust.MEDIUM


def _types(*items: tuple[str, EffectClass]) -> MappingProxyType[str, ActionType]:
    return MappingProxyType({n: ActionType(n, e) for n, e in items})


ACTION_TYPES = _types(
    ("mail.read", EffectClass.READ),
    ("calendar.read", EffectClass.READ),
    ("knowledge.ask", EffectClass.READ),
    # Reading through a tool server of the platform (ADR 0032).
    ("tool.read", EffectClass.READ),
    ("mail.mark", EffectClass.PRIVATE_SCOPE),
    ("mail.move", EffectClass.PRIVATE_SCOPE),
    ("mail.draft", EffectClass.PRIVATE_SCOPE),
    ("calendar.tentative", EffectClass.PRIVATE_SCOPE),
    ("task.create", EffectClass.PRIVATE_SCOPE),
    # A private app draft the person opens and confirms in the app (ADR 0036).
    ("app.draft", EffectClass.PRIVATE_SCOPE),
    ("chat.reply", EffectClass.OWN_ROOM_REPLY),
    ("wiki.edit", EffectClass.SHARED_CONTENT),
    ("docs.edit", EffectClass.SHARED_CONTENT),
    ("mail.send_external", EffectClass.THIRD_PARTY),
    ("mail.send_internal", EffectClass.THIRD_PARTY),
    ("calendar.invite", EffectClass.THIRD_PARTY),
    ("workflow.start", EffectClass.THIRD_PARTY),
    ("mail.delete", EffectClass.FORBIDDEN),
    ("payment.execute", EffectClass.FORBIDDEN),
    ("contract.sign", EffectClass.FORBIDDEN),
    ("rights.change", EffectClass.FORBIDDEN),
    ("personnel.decide", EffectClass.FORBIDDEN),
)


class LevelError(ValueError):
    def __init__(self, message: str, code: str, ceiling: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.ceiling = ceiling


@dataclass(frozen=True)
class Limits:
    flow: bool
    model_fit: bool


@dataclass(frozen=True)
class Ceilings:
    by_class: MappingProxyType[EffectClass, int]
    by_target: MappingProxyType[tuple[EffectClass, str], int] = field(
        default_factory=lambda: MappingProxyType({})
    )
    # One action type opened or narrowed apart from its class (ADR 0029).
    by_action: MappingProxyType[str, int] = field(default_factory=lambda: MappingProxyType({}))

    def for_action(self, action: ActionType, target: str | None = None) -> int:
        """The ceiling of one action type: its own if the organisation set one."""
        own = self.by_action.get(action.name)
        scoped = self.for_class(action.effect, target)
        if own is None:
            return scoped
        narrowed = (action.effect, target) in self.by_target if target is not None else False
        return min(own, scoped) if narrowed else own

    def with_action(self, action: ActionType, level: int) -> Ceilings:
        if not 0 <= level <= action.effect.max_level:
            raise LevelError(
                f"{action.name}: {level} is above the class maximum {action.effect.max_level}",
                "ASSIST-LEVEL-ABOVE-MAXIMUM",
                action.effect.max_level,
            )
        return replace(self, by_action=MappingProxyType({**self.by_action, action.name: level}))

    def for_class(self, effect: EffectClass, target: str | None = None) -> int:
        base = self.by_class[effect]
        if target is not None and (effect, target) in self.by_target:
            return min(base, self.by_target[(effect, target)])
        return base

    def with_class(
        self, effect: EffectClass, level: int, *, checked_passage: bool = False
    ) -> Ceilings:
        allowed = effect.max_level
        if effect is EffectClass.SHARED_CONTENT and checked_passage:
            allowed = CHECKED_PASSAGE_MAX
        if not 0 <= level <= allowed:
            raise LevelError(
                f"{effect.value}: {level} is above the class maximum {allowed}",
                "ASSIST-LEVEL-ABOVE-MAXIMUM",
                allowed,
            )
        updated = dict(self.by_class)
        updated[effect] = level
        return replace(self, by_class=MappingProxyType(updated))

    def with_target(self, effect: EffectClass, target: str, level: int) -> Ceilings:
        if level > self.by_class[effect]:
            raise LevelError(
                f"{effect.value}/{target}: a target ceiling only narrows the class ceiling",
                "ASSIST-LEVEL-ABOVE-CEILING",
                self.by_class[effect],
            )
        updated = dict(self.by_target)
        updated[(effect, target)] = level
        return replace(self, by_target=MappingProxyType(updated))


def default_ceilings() -> Ceilings:
    """SE-21: reading free, own scope level 2, everything else level 1."""
    return Ceilings(
        MappingProxyType(
            {
                EffectClass.READ: 5,
                EffectClass.PRIVATE_SCOPE: 2,
                EffectClass.OWN_ROOM_REPLY: 1,
                EffectClass.SHARED_CONTENT: 1,
                EffectClass.THIRD_PARTY: 1,
                EffectClass.FORBIDDEN: 0,
            }
        )
    )


def cap(action: ActionType, ceilings: Ceilings, limits: Limits, target: str | None = None) -> int:
    """Highest level that may be set for an action type."""
    level = ceilings.for_action(action, target)
    if action.effect is EffectClass.READ:
        return level
    if not limits.flow:
        level = min(level, WITHOUT_FLOW)
    if not limits.model_fit:
        level = min(level, WITHOUT_FIT_MODEL)
    return level


def offered_levels(
    action: ActionType, ceilings: Ceilings, limits: Limits, target: str | None = None
) -> list[int]:
    return list(range(cap(action, ceilings, limits, target) + 1))


def validate_setting(
    action: ActionType,
    level: int,
    ceilings: Ceilings,
    limits: Limits,
    target: str | None = None,
) -> None:
    if action.effect is EffectClass.FORBIDDEN:
        if level != 0:
            raise LevelError(f"{action.name} is forbidden", "ASSIST-LEVEL-FORBIDDEN", 0)
        return
    highest = cap(action, ceilings, limits, target)
    if not 0 <= level <= highest:
        raise LevelError(
            f"{action.name}: level {level} is above the ceiling {highest}",
            "ASSIST-LEVEL-ABOVE-CEILING",
            highest,
        )


def effective_level(
    action: ActionType,
    person_level: int,
    ceilings: Ceilings,
    limits: Limits,
    target: str | None = None,
) -> int:
    if action.effect is EffectClass.FORBIDDEN:
        return 0
    return max(0, min(person_level, cap(action, ceilings, limits, target), MAX_LEVEL))
