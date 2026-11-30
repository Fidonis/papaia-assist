"""The kit's test catalog of the platform for the frame (ADR 0045).

`papaia_kit` ships a valid `platform/services.json` with every module of the
platform (contract vectors `from.json`); the pages read it through the same
reader as in operation.
"""

from __future__ import annotations

import json
import tempfile
from functools import cache
from pathlib import Path

from papaia_kit import contract_dir

from app.shell import PlatformCatalog

_DIR = tempfile.TemporaryDirectory(prefix="assist-catalog-")


def catalog_data() -> dict[str, object]:
    data: dict[str, object] = json.loads(
        (contract_dir() / "vectors" / "from.json").read_text(encoding="utf-8")
    )["catalog"]
    return data


@cache
def platform() -> PlatformCatalog:
    path = Path(_DIR.name) / "services.json"
    path.write_text(json.dumps(catalog_data()), encoding="utf-8")
    return PlatformCatalog(path)
