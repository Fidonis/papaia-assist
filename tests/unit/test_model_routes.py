"""The class ceiling of each model alias from the platform catalog (ASS-36-A1, PLT-06).

The catalog's `models[].max_class` bounds an alias; `ASSIST_MODEL_MAX_CLASS` can
only lower it. Every gap in the catalog closes the route instead of falling back
to the operator's class. The fixture is the platform's golden catalog of the
model gateway profile (source in `core-gateway.services.json.source`).
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from papaia_kit.catalog import ServicesReader

from app.core.content import DataClass
from app.models.client import ModelClient, ModelError
from app.models.gateway import CHAT, STRUCTURED, env_class
from app.models.routes import (
    ALIAS_DUPLICATE,
    ALIAS_MISSING,
    CATALOG_ABSENT,
    CATALOG_INVALID,
    CLASS_MISSING,
    CLASS_UNKNOWN,
    ENTRY_INVALID,
    MODELS_EMPTY,
    MODELS_MISSING,
    REASONS,
    ROUTE_CLASS_CODE,
    CatalogRoutes,
    Route,
    route_of,
)

FIXTURE = Path(__file__).parents[1] / "data" / "platform" / "core-gateway.services.json"


def golden() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return document


def write(path: Path, document: dict[str, Any] | str) -> Path:
    """Replace the file by rename, as the core does."""
    text = document if isinstance(document, str) else json.dumps(document)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def with_class(document: dict[str, Any], alias: str, value: object) -> dict[str, Any]:
    out = copy.deepcopy(document)
    for m in out["models"]:
        if m["alias"] == alias:
            m["max_class"] = value
    return out


def routes(path: Path | None, env: str = "confidential") -> CatalogRoutes:
    reader = ServicesReader(path) if path is not None else None
    return CatalogRoutes(reader, env=env, planner=CHAT, reader_alias=STRUCTURED)


def test_the_fixture_is_the_platforms_golden_catalog_unchanged() -> None:
    source = dict(
        line.split(": ", 1)
        for line in FIXTURE.with_name(FIXTURE.name + ".source").read_text().splitlines()
        if line and not line.startswith("#")
    )
    assert source["commit"] == "0964ed50be82a88ed65604cb0c38d56f4a76cf86"
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == source["sha256"]


@pytest.mark.req("AR-12", "SE-14")
def test_the_golden_catalog_gives_each_alias_its_own_class(tmp_path: Path) -> None:
    path = write(tmp_path / "services.json", golden())
    now = routes(path, env="professional_secret").current()
    # papaia-chat confidential, papaia-structured personal (rounded down to internal).
    assert now.planner == Route(CHAT, "professional_secret", "confidential", DataClass.CONFIDENTIAL)
    assert now.reader == Route(STRUCTURED, "professional_secret", "personal", DataClass.INTERNAL)
    assert now.closed() == ()


@pytest.mark.req("AR-12")
def test_the_operators_class_only_lowers_the_catalog_class(tmp_path: Path) -> None:
    # ASS-36-A1: catalog internal, operator confidential -> internal.
    path = write(tmp_path / "services.json", with_class(golden(), CHAT, "internal"))
    assert routes(path, env="confidential").current().planner.ceiling is DataClass.INTERNAL
    # Catalog confidential, operator internal -> internal.
    write(path, golden())
    assert routes(path, env="internal").current().planner.ceiling is DataClass.INTERNAL
    # Operator public -> public, whatever the catalog says.
    assert routes(path, env="public").current().reader.ceiling is DataClass.PUBLIC


def test_a_test_backend_counts_at_most_internal() -> None:
    entry = {"alias": CHAT, "features": ["chat"], "context": 4096, "test_backend": True}
    document = {"models": [{**entry, "max_class": "confidential"}]}
    assert route_of(document, CHAT, env="professional_secret").ceiling is DataClass.INTERNAL
    document = {"models": [{**entry, "max_class": "public"}]}
    assert route_of(document, CHAT, env="professional_secret").ceiling is DataClass.PUBLIC


def _closed(r: Route, reason: str) -> None:
    assert r.closed and r.ceiling is None and r.reason == reason and r.catalog == ""


@pytest.mark.req("AR-12")
def test_an_empty_models_block_closes_every_route(tmp_path: Path) -> None:
    path = write(tmp_path / "services.json", {**golden(), "models": []})
    now = routes(path).current()
    _closed(now.planner, MODELS_EMPTY)
    _closed(now.reader, MODELS_EMPTY)


@pytest.mark.req("AR-12")
def test_a_missing_models_block_closes_every_route(tmp_path: Path) -> None:
    document = golden()
    del document["models"]
    # The kit's schema requires the block: the reader takes no catalog at all.
    path = write(tmp_path / "services.json", document)
    _closed(routes(path).current().planner, CATALOG_INVALID)
    # Read without the kit (a catalog the reader took before the block was required).
    _closed(route_of(document, CHAT, env="confidential"), MODELS_MISSING)
    _closed(route_of({"models": None}, CHAT, env="confidential"), MODELS_MISSING)


@pytest.mark.req("AR-12")
def test_an_alias_without_a_class_is_closed(tmp_path: Path) -> None:
    document = golden()
    del document["models"][0]["max_class"]
    path = write(tmp_path / "services.json", document)
    _closed(routes(path).current().planner, CATALOG_INVALID)
    _closed(route_of(document, CHAT, env="confidential"), CLASS_MISSING)


@pytest.mark.req("AR-12", "SE-14")
@pytest.mark.parametrize(
    "value", ["bogus", "", "Confidential", "CONFIDENTIAL", " internal", 3, None]
)
def test_a_class_that_is_not_exactly_a_value_of_the_scale_is_closed(
    tmp_path: Path, value: object
) -> None:
    path = write(tmp_path / "services.json", with_class(golden(), CHAT, value))
    now = routes(path).current()
    _closed(now.planner, CATALOG_INVALID)
    _closed(route_of(with_class(golden(), CHAT, value), CHAT, env="confidential"), CLASS_UNKNOWN)


@pytest.mark.req("AR-12")
def test_an_alias_missing_from_the_block_is_closed_and_the_other_stays_open(
    tmp_path: Path,
) -> None:
    document = golden()
    document["models"] = [m for m in document["models"] if m["alias"] != CHAT]
    path = write(tmp_path / "services.json", document)
    now = routes(path).current()
    _closed(now.planner, ALIAS_MISSING)
    assert now.reader.ceiling is DataClass.INTERNAL
    assert [r.alias for r in now.closed()] == [CHAT]


def test_an_alias_named_twice_or_with_an_unknown_field_is_closed() -> None:
    document = golden()
    document["models"].append(copy.deepcopy(document["models"][0]))
    _closed(route_of(document, CHAT, env="confidential"), ALIAS_DUPLICATE)
    document = golden()
    document["models"][0]["route"] = "elsewhere"
    _closed(route_of(document, CHAT, env="confidential"), ENTRY_INVALID)
    document = golden()
    document["models"][0]["test_backend"] = "no"
    _closed(route_of(document, CHAT, env="confidential"), ENTRY_INVALID)


@pytest.mark.req("AR-12")
def test_a_missing_or_unset_catalog_closes_every_route(tmp_path: Path) -> None:
    _closed(routes(tmp_path / "services.json").current().planner, CATALOG_ABSENT)
    now = routes(None).current()
    _closed(now.planner, CATALOG_ABSENT)
    _closed(now.reader, CATALOG_ABSENT)


@pytest.mark.req("AR-12")
def test_an_invalid_catalog_closes_every_route_even_after_a_valid_one(tmp_path: Path) -> None:
    path = write(tmp_path / "services.json", golden())
    rs = routes(path)
    assert rs.current().closed() == ()
    # The kit's reader keeps its last valid state; the routes do not.
    write(path, "{ not json")
    _closed(rs.current().planner, CATALOG_INVALID)
    path.unlink()
    _closed(rs.current().reader, CATALOG_INVALID)


@pytest.mark.req("AR-12")
def test_a_lowered_class_applies_at_the_next_read_without_a_restart(tmp_path: Path) -> None:
    path = write(tmp_path / "services.json", golden())
    rs = routes(path)
    assert rs.current().planner.ceiling is DataClass.CONFIDENTIAL
    write(path, with_class(golden(), CHAT, "internal"))
    assert rs.current().planner.ceiling is DataClass.INTERNAL


def test_a_reason_is_one_of_the_fixed_words_never_a_catalog_value(tmp_path: Path) -> None:
    path = write(tmp_path / "services.json", golden())
    for value in ("bogus-Ä", "x" * 300):
        r = route_of(with_class(golden(), CHAT, value), CHAT, env="internal")
        assert r.reason in REASONS and value not in repr(r)
    assert routes(path).current().planner.reason == ""


def test_the_operators_class_must_be_one_of_the_scale() -> None:
    with pytest.raises(ValueError, match="scale"):
        CatalogRoutes(None, env="restricted", planner=CHAT, reader_alias=STRUCTURED)
    assert env_class({"ASSIST_MODEL_MAX_CLASS": "employee"}) == "employee"
    with pytest.raises(SystemExit):
        env_class({"ASSIST_MODEL_MAX_CLASS": "Internal"})


@pytest.mark.req("AR-12")
def test_the_model_client_calls_no_closed_route(tmp_path: Path) -> None:
    sent: list[httpx.Request] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    document = golden()
    document["models"] = [m for m in document["models"] if m["alias"] != STRUCTURED]
    rs = routes(write(tmp_path / "services.json", document))
    http = httpx.AsyncClient(base_url="http://litellm", transport=httpx.MockTransport(gateway))
    client = ModelClient(http, key="k", routes=rs.route)
    messages = [{"role": "user", "content": "x"}]
    with pytest.raises(ModelError) as err:
        asyncio.run(client.chat(STRUCTURED, messages))
    assert err.value.code == ROUTE_CLASS_CODE
    assert err.value.error_class == "upstream_unavailable"
    assert sent == []
    # The open route is called.
    assert asyncio.run(client.chat(CHAT, messages))["content"] == "ok"
    assert len(sent) == 1


@pytest.mark.req("AR-12")
def test_assist_core_reads_the_routes_from_the_catalog_it_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import main  # noqa: PLC0415

    path = write(tmp_path / "services.json", with_class(golden(), CHAT, "internal"))
    env = {"ASSIST_MODEL_MAX_CLASS": "confidential", "ASSIST_PLATFORM_CATALOG": str(path)}
    now = main.model_routes(env).current()
    assert (now.planner.alias, now.reader.alias) == (CHAT, STRUCTURED)
    assert now.planner.ceiling is DataClass.INTERNAL
    # Without the setting there is no catalog: every route is closed.
    now = main.model_routes({"ASSIST_MODEL_MAX_CLASS": "confidential"}).current()
    assert now.closed() == (now.planner, now.reader)
    assert now.planner.reason == CATALOG_ABSENT
    # The client of assist-core asks the same routes before a call.
    monkeypatch.setenv("ASSIST_LITELLM_URL", "http://litellm:4000")
    monkeypatch.setenv("ASSIST_LITELLM_KEY", "k")
    rs = main.model_routes(env)
    client = main.model_client(env, rs)
    assert client.routes is not None and client.routes(CHAT) == rs.route(CHAT)
    assert main.model_client(env).routes is None
