"""Check the workflow catalogue with the validator of papaia Flow.

The validator is not a dependency of this module (it needs a CEL runtime). It
runs from a copy of Flow's `papaia_flow_definition` package outside this
repository, in a throw-away environment:

  cp -R ../papaia-flow/packages/flow-definition/src/papaia_flow_definition COPY/
  uv run --no-project --isolated --with "PyYAML>=6.0.3,<7" \
      --with "jsonschema>=4.25,<5" --with "cel-expr-python==0.1.4" \
      python -I scripts/validate_flow_catalog.py src/app/flows COPY
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    flows, copy = Path(sys.argv[1]), sys.argv[2]
    sys.path.insert(0, copy)
    from papaia_flow_definition.validator import (  # type: ignore[import-not-found]  # noqa: PLC0415
        validate_text,
    )

    out = {}
    for p in sorted(flows.glob("*.yaml")):
        r = validate_text(p.read_text(encoding="utf-8"))
        out[p.stem] = {
            "ok": r.ok,
            "issues": [i.to_dict() for i in r.issues],
            "warnings": [w.to_dict() for w in r.warnings],
            "definition_digest": r.definition_digest,
        }
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0 if all(v["ok"] for v in out.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
