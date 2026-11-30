"""Cases across channels of the same principal (FA-04).

A case keeps its data class and origin. It continues in another channel of
the same principal only if that channel's ceiling covers the data class.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace

from app.core.content import DataClass


class CaseError(PermissionError):
    code = "ASSIST-CASE-CEILING"


@dataclass(frozen=True)
class Case:
    id: str
    principal: str
    channel: str
    origin: str
    data_class: DataClass


@dataclass
class Cases:
    _cases: dict[str, Case] = field(default_factory=dict)

    def open(
        self, principal: str, *, channel: str, ceiling: DataClass, data_class: DataClass
    ) -> str:
        if data_class > ceiling:
            raise CaseError("the channel's ceiling is below the case")
        cid = uuid.uuid4().hex
        self._cases[cid] = Case(cid, principal, channel, channel, data_class)
        return cid

    def continue_in(self, cid: str, principal: str, *, channel: str, ceiling: DataClass) -> Case:
        c = self._cases[cid]
        if c.principal != principal:
            raise PermissionError("a case continues only with its principal")
        if c.data_class > ceiling:
            raise CaseError("the channel's ceiling is below the case")
        c = replace(c, channel=channel)
        self._cases[cid] = c
        return c
