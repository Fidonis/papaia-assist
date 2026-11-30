"""No person is configured by a variable (ASS-01-A2).

One installation serves every person: the person of a turn comes from the
signed event, never from the environment. The names of the former settings
must not appear in the product's code, images, package or example settings,
not even as part of a longer name, so a plain text search finds nothing.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# The search of ASS-01-A2: the code, the images, the add-on package and the
# example settings of the repository and of the package.
SEARCHED = ("src", "docker", "deploy", ".env.example")
REMOVED = ("ASSIST_PRINCIPAL", "ASSIST_PERSON", "ASSIST_LINKED", "ASSIST_MEMBER_PERSONS")


def _files() -> list[Path]:
    out: list[Path] = []
    for name in SEARCHED:
        path = ROOT / name
        assert path.exists(), name
        out += [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
    return out


@pytest.mark.req("AR-02", "OP-01")
def test_no_former_person_setting_appears_in_the_product() -> None:
    files = _files()
    assert any(p.name == ".env.example" for p in files)
    hits = sorted(
        (p.relative_to(ROOT).as_posix(), name)
        for p in files
        for name in REMOVED
        if name.encode() in p.read_bytes()
    )
    assert hits == []
