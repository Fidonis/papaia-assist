"""Trust mark, origin and data class of every piece of content (AR-03, SE-14).

A result derived from several inputs is trusted only if every input is, keeps
the origins of all inputs and carries the highest data class among them. The
data class of a case only rises. An unknown class counts as the highest.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum


class DataClass(IntEnum):
    PUBLIC = 0
    INTERNAL = 1
    CONFIDENTIAL = 2
    RESTRICTED = 3

    @classmethod
    def highest(cls) -> DataClass:
        return cls.RESTRICTED

    @classmethod
    def parse(cls, value: str | None) -> DataClass:
        if value is None:
            return cls.highest()
        try:
            return cls[value.strip().upper()]
        except KeyError:
            return cls.highest()


@dataclass(frozen=True)
class Origin:
    source: str
    message: str | None = None


@dataclass(frozen=True)
class Content:
    text: str
    trusted: bool
    data_class: DataClass
    origin: Origin | None = None
    derived_from: tuple[Origin, ...] = ()

    @property
    def origins(self) -> tuple[Origin, ...]:
        if self.derived_from:
            return self.derived_from
        return (self.origin,) if self.origin else ()


def combine(text: str, parts: Iterable[Content]) -> Content:
    items = list(parts)
    origins: list[Origin] = []
    for p in items:
        for o in p.origins:
            if o not in origins:
                origins.append(o)
    return Content(
        text=text,
        trusted=all(p.trusted for p in items),
        data_class=max((p.data_class for p in items), default=DataClass.highest()),
        derived_from=tuple(origins),
    )


@dataclass(frozen=True)
class CaseClass:
    value: DataClass

    def raise_to(self, other: DataClass) -> CaseClass:
        return CaseClass(max(self.value, other))
