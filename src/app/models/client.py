"""Calls to the model gateway with the module key (M-01, M-02, FA-75).

The core gives the module one key for exactly its declared aliases, with a
budget tag. Every request is checked against the declared needs before it
leaves; an answer is reduced to the unified fields. When the budget or the
rate is exhausted, the gateway is unreachable or the model cannot do what was
asked, the caller gets a coded error that the conversation turns into an
understandable message instead of breaking off.

Every request carries its data class in `x-papaia-data-class` (ASS-36, PLT-06):
the ceiling of its route in the platform catalog, or in assist-reader the
class the core sent with the text. A request with neither, or with a class off
the scale or above its route or the declared class, never leaves.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import httpx
from papaia_kit import data_classes

from app.models.gateway import (
    CLASS_HEADER,
    DECLARED_MAX_CLASS,
    MEMORY_HEADER,
    NEEDS,
    ModelError,
    check_request,
    class_exceeded,
    class_invalid,
    classify,
    message_of,
)
from app.models.routes import ROUTE_CLASS_CODE, Route

__all__ = ["ModelClient", "ModelError"]


def _parse(value: object) -> data_classes.DataClass:
    """Exactly a lowercase value of the kit's scale, as the gateway takes it."""
    if not isinstance(value, str):
        raise class_invalid("not a class of the scale")
    try:
        return data_classes.parse(value)
    except data_classes.UnknownDataClassError:
        raise class_invalid("not a class of the scale") from None


class ModelClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        key: str,
        needs: Mapping[str, frozenset[str]] = NEEDS,
        routes: Callable[[str], Route] | None = None,
    ) -> None:
        self.http = http
        self.key = key
        self.needs = needs
        # assist-core: the route of the alias in the platform catalog, read
        # before every call; a closed route gets no call (ASS-36-A1). The
        # reader service has no catalog: it only reads what the core sends it,
        # with the class of the reader alias's route, and names that class.
        self.routes = routes

    def _data_class(self, model: str, given: object) -> str:
        """The class header of a request: never empty, never above route or declaration."""
        route = self.routes(model) if self.routes is not None else None
        if route is not None and route.closed:
            # Like the gateway's unknown route class: not usable now, no other route tried.
            raise ModelError(
                "the platform catalog names no valid class for this model route",
                ROUTE_CLASS_CODE,
                "upstream_unavailable",
            )
        if given is None:
            if route is None:
                raise ModelError(
                    "request refused: no data class for this request",
                    "ASSIST-MODEL-REQUEST",
                    "contract_mismatch",
                )
            return route.data_class
        cls = _parse(given)
        if cls > data_classes.parse(DECLARED_MAX_CLASS):
            raise class_exceeded("above the class the module declared")
        if route is not None and cls > data_classes.parse(route.data_class):
            raise class_exceeded("above the class of the model route")
        return cls.id

    async def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        data_class: str | None = None,
        company_up_to: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """One request; `data_class` is the class of what it carries when the caller knows it.

        `company_up_to`: the class everybody who reads the answer may see. The gateway then
        adds what the company keeps, unless the request names a higher class (ADR 0072).
        """
        check_request(model, messages, extra, self.needs)
        header = self._data_class(model, data_class)
        headers = {"Authorization": f"Bearer {self.key}", CLASS_HEADER: header}
        if company_up_to is not None and _parse(header) <= _parse(company_up_to):
            headers[MEMORY_HEADER] = "company"
        try:
            r = await self.http.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": model, "messages": messages, **extra},
            )
        except httpx.ReadTimeout as exc:
            # The gateway may well answer later: the log then names the time limit.
            raise ModelError("no answer within the time limit", "ASSIST-MODEL-TIMEOUT") from exc
        except httpx.HTTPError as exc:
            raise ModelError("model gateway unreachable", "ASSIST-MODEL-UNREACHABLE") from exc
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code != httpx.codes.OK:
            raise classify(r.status_code, body, r.headers)
        return message_of(body)
