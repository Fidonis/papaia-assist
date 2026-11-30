"""Which model may see what (AR-12, AR-14).

Models are reached only through LiteLLM. The data class of the case decides
the allowed routes: hosted routes carry a maximum class, local routes take
every class. The fitness result of a route (AR-14, from the shipped test set)
limits the levels from 4 on (SE-25).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.core.content import DataClass


class PolicyError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ModelRoute:
    name: str
    local: bool
    fit: bool
    max_class: DataClass = DataClass.RESTRICTED


class ModelPolicy:
    def __init__(self, routes: Iterable[ModelRoute]) -> None:
        self.routes = {r.name: r for r in routes}

    def allowed(self, cls: DataClass) -> list[ModelRoute]:
        return [r for r in self.routes.values() if cls <= r.max_class]

    def choose(self, cls: DataClass, *, prefer: str) -> ModelRoute:
        route = self.routes.get(prefer)
        if route is None:
            raise PolicyError(f"unknown model route {prefer}", "ASSIST-MODEL-UNKNOWN")
        if cls > route.max_class:
            raise PolicyError(
                f"{prefer} may not see data of class {cls.name.lower()}", "ASSIST-MODEL-DATA-CLASS"
            )
        return route


def for_mandate(policy: ModelPolicy, *, strict_local: bool) -> ModelPolicy:
    """DS-10: a strictly local mandate sees only local routes."""
    if not strict_local:
        return policy
    return ModelPolicy(r for r in policy.routes.values() if r.local)
