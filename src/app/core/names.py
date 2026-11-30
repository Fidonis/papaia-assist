"""Names of assistants (FA-79, ADR 0020).

Every personal assistant starts as Fido. Persons name their personal
assistant freely; equal names are allowed because a call is resolved through
the calling person. Names of team and function assistants are reserved by
the administration and cannot be taken.

A name must not mislead (FA-05): it is short and plain, it does not sound
like an office of the company, and it is not the name of a person of the
installation. Every channel adds the disclosure; it is never part of the name.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

DEFAULT_NAME = "Fido"
MAX_NAME_LENGTH = 24

_PLAIN = re.compile(r"^[^\W\d_][\w' -]{1,23}$")
# Names that read like an office or a function of the company.
_OFFICIAL = frozenset(
    {"admin", "administrator", "system", "support", "service", "it", "hr", "security", "root"}
)


class AssistantNameError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def _norm(name: str) -> str:
    return " ".join(name.casefold().split())


def check_name(name: str, *, others: Iterable[str] = ()) -> str:
    """Return the cleaned name, or raise `AssistantNameError`."""
    name = name.strip()
    if not _PLAIN.fullmatch(name) or "_" in name:
        raise AssistantNameError("a name has 2 to 24 plain characters", "ASSIST-NAME-INVALID")
    if _norm(name) in _OFFICIAL or _norm(name) in {_norm(o) for o in others}:
        raise AssistantNameError(f"{name} would mislead", "ASSIST-NAME-INVALID")
    return name


class NameRegistry:
    def __init__(self) -> None:
        self._reserved: dict[str, str] = {}
        self._personal: dict[str, str] = {}

    def reserve(self, name: str, *, by: str, target: str | None = None) -> None:
        del by  # recorded by the caller in the governance chain
        self._reserved[_norm(name)] = target or f"function:{_norm(name)}"

    def name_personal(self, person: str, name: str, *, others: Iterable[str] = ()) -> None:
        name = check_name(name, others=others)
        if _norm(name) in self._reserved:
            raise AssistantNameError(f"{name} is reserved", "ASSIST-NAME-RESERVED")
        self._personal[person] = name

    def resolve(self, name: str, *, caller: str) -> str | None:
        n = _norm(name)
        if n in self._reserved:
            return self._reserved[n]
        own = self._personal.get(caller)
        if own is not None and _norm(own) == n:
            return f"personal:{caller}"
        return None
