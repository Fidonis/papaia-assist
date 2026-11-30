"""The class ceiling of each model alias from the platform catalog (ASS-36-A1, PLT-06).

The platform names the highest data class of every model route in its catalog
(`models[].max_class` in `platform/services.json`), and a module takes the
class of a route only from there, never from its own configuration. The
operator's `ASSIST_MODEL_MAX_CLASS` can only lower it, and neither rises above
the class the module declared for its needs. The effective ceiling of an alias
is the lowest of these on the platform scale, rounded down to the
assistant's scale; the room's own class lowers it further in the turn.

Every gap closes the route: no catalog or one the kit's reader does not accept,
no `models` block or an empty one, the alias missing or named twice, an entry
with an unknown field, a class missing or not exactly a value of the scale. A
closed route gets no model call; the env value is never used in its place.
A reason is one of a fixed set of words, never a value read from the catalog.
The ceiling of an open route, on the platform scale, is the class header of
every request on it (`Route.data_class`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from papaia_kit import data_classes
from papaia_kit.catalog import ServicesReader

from app.core.content import DataClass
from app.models.gateway import DECLARED_MAX_CLASS, ROUTE_CLASS_CODE, on_assist, on_platform

__all__ = ["ROUTE_CLASS_CODE", "CatalogRoutes", "Route", "RouteCeilings", "RoutePort", "route_of"]
# A test backend counts at most this class, whatever the catalog says.
TEST_BACKEND_MAX = "internal"
_FIELDS = frozenset({"alias", "features", "context", "max_class", "test_backend"})

# Why a route is closed: a fixed set, safe for journal and audit.
CATALOG_ABSENT = "catalog_absent"
CATALOG_INVALID = "catalog_invalid"
MODELS_MISSING = "models_missing"
MODELS_EMPTY = "models_empty"
ALIAS_MISSING = "alias_missing"
ALIAS_DUPLICATE = "alias_duplicate"
ENTRY_INVALID = "entry_invalid"
CLASS_MISSING = "class_missing"
CLASS_UNKNOWN = "class_unknown"
REASONS = frozenset(
    {
        CATALOG_ABSENT,
        CATALOG_INVALID,
        MODELS_MISSING,
        MODELS_EMPTY,
        ALIAS_MISSING,
        ALIAS_DUPLICATE,
        ENTRY_INVALID,
        CLASS_MISSING,
        CLASS_UNKNOWN,
    }
)


@dataclass(frozen=True)
class Route:
    """One alias: the classes it was bounded by and its ceiling on the assistant's scale.

    `env` and `catalog` are ids of the platform scale; `catalog` is empty when
    the catalog gave none that counts. Without a ceiling the route is closed
    and `reason` says why.
    """

    alias: str
    env: str
    catalog: str = ""
    ceiling: DataClass | None = None
    reason: str = ""

    @property
    def closed(self) -> bool:
        return self.ceiling is None

    @property
    def data_class(self) -> str:
        """The class header of a request on this route; empty for a closed route."""
        return "" if self.ceiling is None else on_platform(self.ceiling)


@dataclass(frozen=True)
class RouteCeilings:
    """The routes of one turn: the planner's and the reader's alias, read once."""

    planner: Route
    reader: Route

    def closed(self) -> tuple[Route, ...]:
        """The closed routes of the turn, each alias once."""
        seen: dict[str, Route] = {}
        for r in (self.planner, self.reader):
            if r.closed:
                seen.setdefault(r.alias, r)
        return tuple(seen.values())


class RoutePort(Protocol):
    """Where a turn takes the ceilings of its model routes from."""

    def current(self) -> RouteCeilings: ...


def _closed(alias: str, env: str, reason: str, catalog: str = "") -> Route:
    return Route(alias, env, catalog, None, reason)


def _entries(models: Iterable[Any], alias: str) -> list[Mapping[str, Any]]:
    return [m for m in models if isinstance(m, Mapping) and m.get("alias") == alias]


def route_of(document: Mapping[str, Any] | None, alias: str, *, env: str) -> Route:
    """The route of `alias` in a catalog the kit's reader accepted (`Catalog.data`).

    `env` is the operator's class, already checked at the start (`env_class`).
    """
    if document is None:
        return _closed(alias, env, CATALOG_ABSENT)
    if "models" not in document:
        return _closed(alias, env, MODELS_MISSING)
    models = document["models"]
    if not isinstance(models, list | tuple):
        return _closed(alias, env, MODELS_MISSING)
    if not models:
        return _closed(alias, env, MODELS_EMPTY)
    found = _entries(models, alias)
    if not found:
        return _closed(alias, env, ALIAS_MISSING)
    if len(found) > 1:
        return _closed(alias, env, ALIAS_DUPLICATE)
    entry = found[0]
    backend = entry.get("test_backend", False)
    if set(entry) - _FIELDS or not isinstance(backend, bool):
        return _closed(alias, env, ENTRY_INVALID)
    if "max_class" not in entry:
        return _closed(alias, env, CLASS_MISSING)
    try:
        # Exactly a value of the kit's scale: no other spelling, no default.
        catalog = data_classes.parse(entry["max_class"])
    except data_classes.UnknownDataClassError:
        return _closed(alias, env, CLASS_UNKNOWN)
    bound = catalog
    if backend:
        bound = min(bound, data_classes.parse(TEST_BACKEND_MAX))
    bound = min(bound, data_classes.parse(env))
    # Never above the class the module declared: the gateway refuses that too.
    bound = min(bound, data_classes.parse(DECLARED_MAX_CLASS))
    return Route(alias, env, catalog.id, on_assist(bound.id))


class CatalogRoutes:
    """The routes from the platform catalog, read anew with the kit's reader on every turn.

    A class lowered in the catalog applies from the next turn without a
    restart. A catalog the reader holds only as its last valid state (the file
    is now missing or invalid) counts as no catalog.
    """

    def __init__(
        self, reader: ServicesReader | None, *, env: str, planner: str, reader_alias: str
    ) -> None:
        if env not in data_classes.ids():
            raise ValueError("env is no class of the platform scale")
        self.catalog, self.env = reader, env
        self.planner, self.reader_alias = planner, reader_alias

    def _document(self) -> tuple[Mapping[str, Any] | None, str]:
        if self.catalog is None:
            return None, CATALOG_ABSENT
        current = self.catalog.refresh()
        if self.catalog.status.error is not None:
            return None, CATALOG_INVALID
        if current is None:
            return None, CATALOG_ABSENT
        return current.data, ""

    def _route(self, document: Mapping[str, Any] | None, why: str, alias: str) -> Route:
        if why:
            return _closed(alias, self.env, why)
        return route_of(document, alias, env=self.env)

    def current(self) -> RouteCeilings:
        document, why = self._document()
        return RouteCeilings(
            self._route(document, why, self.planner),
            self._route(document, why, self.reader_alias),
        )

    def route(self, alias: str) -> Route:
        """One alias, read now: the check before any model call of the core."""
        document, why = self._document()
        return self._route(document, why, alias)
