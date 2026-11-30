"""The product package carries no development identity path (ASS-39; release audit R12).

The image holds `src/app` and nothing else of the repository. The password grant of
the development stack and every reading of a token without checking its signature
live under `scripts/` or `tests/`; both clients authenticate with `private_key_jwt`
and never with a client secret.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PRODUCT = ROOT / "src" / "app"
DOCKERFILE = ROOT / "docker" / "assist" / "Dockerfile"
SOURCES = sorted(PRODUCT.rglob("*.py"))


def _calls(tree: ast.AST) -> list[ast.Call]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)]


def _literal(node: ast.AST) -> object:
    try:
        return ast.literal_eval(node)
    except ValueError:
        return None


def _unverified(call: ast.Call) -> bool:
    """`options={"verify_signature": False}` in any call (PyJWT's switch)."""
    for keyword in call.keywords:
        value = _literal(keyword.value) if keyword.arg == "options" else None
        if isinstance(value, dict) and value.get("verify_signature") is False:
            return True
    return False


def _password_grant(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if key is not None and (_literal(key), _literal(value)) == (
                    "grant_type",
                    "password",
                ):
                    return True
    return False


def test_the_image_takes_only_the_product_package() -> None:
    copies = [
        line.split()[1]
        for line in DOCKERFILE.read_text(encoding="utf-8").splitlines()
        if line.startswith("COPY ")
    ]
    assert [c for c in copies if c.startswith(("src", "scripts", "tests", "docker/dev"))] == [
        "src/app"
    ]


@pytest.mark.req("OP-01")
def test_the_product_package_has_no_password_grant() -> None:
    found = [
        p.relative_to(ROOT).as_posix()
        for p in SOURCES
        if _password_grant(ast.parse(p.read_text(encoding="utf-8")))
    ]
    assert found == []


@pytest.mark.req("OP-01")
def test_the_product_package_never_reads_a_token_without_checking_it() -> None:
    found = [
        f"{p.relative_to(ROOT).as_posix()}:{c.lineno}"
        for p in SOURCES
        for c in _calls(ast.parse(p.read_text(encoding="utf-8")))
        if _unverified(c)
    ]
    assert found == []


@pytest.mark.req("OP-01")
def test_the_product_package_names_no_development_values_or_client_secret() -> None:
    pattern = re.compile(
        r"dev-values|ASSIST_DEV_|ClientSecret|client_secret_basic|"
        r"ASSIST_(WEB|GATE)_CLIENT_SECRET|from_dev_values|grant_for_dev_user"
    )
    found = [
        f"{p.relative_to(ROOT).as_posix()}:{n}"
        for p in SOURCES
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert found == []
