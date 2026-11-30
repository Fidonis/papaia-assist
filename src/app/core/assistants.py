"""Assistant register entries (SE-01): exactly one principal and one responsible person."""

from __future__ import annotations

import re
from dataclasses import dataclass

_PRINCIPAL = re.compile(r"^(person|team|function):[a-z0-9][a-z0-9._-]*$")


class AssistantError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AssistantSpec:
    name: str
    principal: str
    responsible: str


def validate_assistant(spec: AssistantSpec) -> None:
    if not _PRINCIPAL.fullmatch(spec.principal):
        raise AssistantError(
            "exactly one principal (person, team or function) is required",
            "ASSIST-ASSISTANT-PRINCIPAL",
        )
    if not spec.responsible.strip():
        raise AssistantError("a responsible person is required", "ASSIST-ASSISTANT-RESPONSIBLE")
    if not spec.name.strip():
        raise AssistantError("a name is required", "ASSIST-ASSISTANT-NAME")
