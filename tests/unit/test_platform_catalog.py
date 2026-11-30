"""Return addresses and the delegation lifetime from the platform catalog (oberflaeche 2.5, E-22).

The cases of `tests/data/from_vectors.json` are the shared vectors of the
platform for the return parameter `from` (and `return_to`, which carries the
same value); every module resolves them the same way.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from app.auth.platform_catalog import CatalogError, CatalogFile, PlatformCatalog

VECTORS = json.loads(
    (Path(__file__).resolve().parents[1] / "data" / "from_vectors.json").read_text("utf-8")
)
CASES = VECTORS["cases"]


def _catalog(**top: Any) -> PlatformCatalog:
    return PlatformCatalog.parse(json.dumps({**VECTORS["catalog"], **top}).encode())


@pytest.mark.req("SE-03")
@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_return_values_resolve_only_to_own_paths_of_the_catalog(case: dict[str, Any]) -> None:
    got = _catalog().resolve_from(case["from"])
    want = case["expect"]
    assert (got and got.url, got and got.running) == (
        (want["url"], want["running"]) if want else (None, None)
    )


@pytest.mark.req("SE-03")
@pytest.mark.parametrize("case", VECTORS["delegation"], ids=lambda c: c["name"])
def test_the_grant_address_of_a_holder_carries_only_a_valid_return(case: dict[str, Any]) -> None:
    assert _catalog().delegation_url(case["holder"], case["return_to"]) == case["expect"]


@pytest.mark.req("SE-03")
def test_a_value_that_is_not_text_is_discarded() -> None:
    assert _catalog().resolve_from(None) is None
    assert _catalog().resolve_from(["me:delegations:-"]) is None


@pytest.mark.req("SE-03")
@pytest.mark.parametrize(
    ("top", "idle", "most"),
    [
        ({}, 90, 180),
        ({"security_profile": "standard"}, 90, 180),
        ({"security_profile": "kritis"}, 7, 30),
        ({"delegations": {"idle_days": 365, "max_days": 365}}, 365, 365),
        ({"delegations": {"max_days": 200}}, 90, 200),
        ({"security_profile": "kritis", "delegations": {"idle_days": 3, "max_days": 14}}, 3, 14),
    ],
)
def test_the_lifetime_is_the_published_value_or_the_profile_default(
    top: dict[str, Any], idle: int, most: int
) -> None:
    life = _catalog(**top).lifetime
    assert (life.idle_days, life.max_days) == (idle, most)


@pytest.mark.req("SE-03")
@pytest.mark.parametrize(
    "top",
    [
        {"delegations": {"max_days": 400}},
        {"delegations": {"max_days": 0}},
        {"delegations": {"max_days": True}},
        {"delegations": {"max_days": "180"}},
        {"delegations": {"idle_days": 200, "max_days": 100}},
        {"delegations": {"max_days": 180, "other": 1}},
        {"delegations": []},
        {"security_profile": "kritis", "delegations": {"max_days": 31}},
        {"security_profile": "kritis", "delegations": {"idle_days": 8, "max_days": 30}},
        {"security_profile": "lax"},
    ],
)
def test_a_lifetime_beyond_the_bounds_makes_the_file_invalid(top: dict[str, Any]) -> None:
    with pytest.raises(CatalogError):
        _catalog(**top)


@pytest.mark.req("SE-03")
@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b'{"services": [], "services": []}',
        b"[]",
        b'{"services": "x"}',
        b'{"services": [{"id": "a", "ui": [{"id": "a", "public_url": "javascript:x"}]}]}',
        b'{"services": [{"id": "a", "ui": [{"id": "a", "public_url": "https://a.example.org",'
        b' "targets": {"t": {"pattern": "//evil.example.org"}}}]}]}',
        b"\xff",
        b" " * (1024 * 1024 + 1),
    ],
)
def test_a_file_the_rules_do_not_allow_is_refused(data: bytes) -> None:
    with pytest.raises(CatalogError):
        PlatformCatalog.parse(data)


@pytest.mark.req("SE-03")
def test_a_changed_file_is_read_again_and_a_broken_one_keeps_the_last_good(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    source = CatalogFile(path)
    assert source.get() is None  # not rendered yet
    path.write_text(json.dumps({**VECTORS["catalog"], "delegations": {"max_days": 180}}))
    first = source.get()
    assert first is not None and first.lifetime.max_days == 180
    path.write_text(json.dumps({**VECTORS["catalog"], "delegations": {"max_days": 365}}))
    os.utime(path, ns=(1, 1))  # another stamp even within the same clock tick
    second = source.get()
    assert second is not None and second.lifetime.max_days == 365
    path.write_text("{broken")
    os.utime(path, ns=(2, 2))
    kept = source.get()
    assert kept is not None and kept.lifetime.max_days == 365
