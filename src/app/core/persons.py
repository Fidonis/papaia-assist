"""The register of persons of the identity provider (ASS-03, F-ASS-02 no. 5).

Flow and Studio name the person of a notice by the id the identity provider
gave her: the subject of her token, which Flow also keeps as `person_id`. A
person may be notified before she ever opened the assistant (ASS-03-A1). The
first notice for her enters that id here, and only the id: no name, no mail
address, nothing of her profile. Her chat window then holds the notice until
she signs in. An id of another format names nobody and is refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

# The subject the identity provider issues: a UUID in its canonical lower-case
# form. The check of migration 0036 holds the same pattern.
PERSON_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def person_id(value: Any) -> str:
    """The value when it is an id of the identity provider; otherwise empty."""
    if isinstance(value, str) and PERSON_ID.fullmatch(value):
        return value
    return ""


def checked(person: str) -> str:
    if not person_id(person):
        raise ValueError("a person is named by the id of the identity provider")
    return person


class Persons(Protocol):
    async def register(self, person: str) -> bool:
        """Enter the id once; True when it was not there before."""
        ...

    async def known(self, person: str) -> bool: ...


@dataclass
class MemoryPersons:
    """For tests and the stand-in; `app.db.persons.DbPersons` keeps it in assist-db."""

    _ids: set[str] = field(default_factory=set)

    async def register(self, person: str) -> bool:
        if checked(person) in self._ids:
            return False
        self._ids.add(person)
        return True

    async def known(self, person: str) -> bool:
        return person in self._ids

    async def ids(self) -> frozenset[str]:
        return frozenset(self._ids)
