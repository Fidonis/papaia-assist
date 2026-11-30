"""`assist-gate` as action provider of papaia Flow (AR-17).

Flow does not offer the run identities `approver` and `owner`. A catalogue
workflow therefore binds the parameters at the gate (`assist/bind@1`), waits
for the approval in Flow and then lets the gate execute exactly the bound
parameters with the person's standing grant (`assist/execute@1`). Parameters
that differ from the bound hash are refused; a binding executes once.
Registration with Flow needs proposal papaia-flow 0002 (d) and sits behind
`ASSIST_FLOW_PROVIDER`.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.auth.grants import GrantMissingError, GrantRegistry
from app.core.approval import params_hash

Action = Callable[[bytes, dict[str, Any]], str]


class ProviderError(PermissionError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Binding:
    id: str
    action: str
    hash: str
    person: str
    grant: str
    target: str


@dataclass
class GateProvider:
    grants: GrantRegistry
    actions: Mapping[str, Action]
    _bound: dict[str, Binding] = field(default_factory=dict)
    _used: set[str] = field(default_factory=set)

    def bind(
        self, action: str, params: dict[str, Any], *, person: str, grant: str, target: str
    ) -> Binding:
        if action not in self.actions:
            raise ProviderError(f"unknown action {action}", "ASSIST-PROVIDER-ACTION")
        b = Binding(
            secrets.token_hex(12), action, params_hash(action, params), person, grant, target
        )
        self._bound[b.id] = b
        return b

    def execute(self, binding: Binding, params: dict[str, Any], *, day: str) -> str:
        b = self._bound.get(binding.id)
        if b is None or b != binding:
            raise ProviderError("unknown binding", "ASSIST-PROVIDER-ACTION")
        if b.id in self._used:
            raise ProviderError("the binding was already executed", "ASSIST-PROVIDER-USED")
        if not hmac.compare_digest(params_hash(b.action, params), b.hash):
            raise ProviderError("parameters differ from the approved ones", "ASSIST-PROVIDER-HASH")
        try:
            secret = self.grants.use(b.grant, person=b.person, target=b.target, day=day)
        except GrantMissingError as exc:
            raise ProviderError(str(exc), "ASSIST-GRANT-MISSING") from None
        self._used.add(b.id)
        return self.actions[b.action](secret, params)
