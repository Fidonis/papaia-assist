"""Stand-in of the model routes of the platform catalog for a conversation turn.

The classes of the two aliases are given directly instead of read from a file;
they are resolved by the same rule as in the core (`app.models.routes.route_of`),
so an unknown class closes the route here too. The default leaves every class
open, so that the operator's ceiling in the test's configuration decides.
"""

from __future__ import annotations

from app.models.gateway import CHAT, STRUCTURED
from app.models.routes import Route, RouteCeilings, route_of

OPEN = "professional_secret"


class Routes:
    def __init__(self, chat: str = OPEN, structured: str = OPEN, *, env: str = OPEN) -> None:
        self.models = [
            {"alias": CHAT, "features": ["chat", "tools"], "context": 16384, "max_class": chat},
            {
                "alias": STRUCTURED,
                "features": ["chat", "json_schema"],
                "context": 16384,
                "max_class": structured,
            },
        ]
        self.env = env

    def current(self) -> RouteCeilings:
        document = {"models": self.models}
        return RouteCeilings(
            route_of(document, CHAT, env=self.env), route_of(document, STRUCTURED, env=self.env)
        )

    def route(self, alias: str) -> Route:
        """One alias, as `CatalogRoutes.route`: what the model client asks before a call."""
        return route_of({"models": self.models}, alias, env=self.env)
