"""Sector scenarios: register, tests bound to them and the German overview.

Reads ``docs/sectors.yaml`` and collects ``@pytest.mark.sector("ID", ...)``
markers from every test file under ``tests/`` (static scan, no test run).
Writes ``docs/spec/branchenszenarien.md``.

``--check`` fails when the overview is out of date, when a marker names an
unknown scenario, when a scenario called covered or partly covered has no
test, or when one without a test gives no reason.

Usage: uv run python scripts/sectors.py [--check]
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTER = REPO_ROOT / "docs" / "sectors.yaml"
OVERVIEW = REPO_ROOT / "docs" / "spec" / "branchenszenarien.md"

STATUS_DE = {
    "covered": "geprüft",
    "partly": "teilweise geprüft",
    "gap": "offen",
    "external": "braucht führendes System",
}
WITH_TEST = {"covered", "partly"}


def load() -> dict[str, Any]:
    return dict(yaml.safe_load(REGISTER.read_text(encoding="utf-8")))


def _ids(decorator: ast.expr) -> list[str]:
    if not isinstance(decorator, ast.Call):
        return []
    func = decorator.func
    if not (isinstance(func, ast.Attribute) and func.attr == "sector"):
        return []
    return [
        a.value for a in decorator.args if isinstance(a, ast.Constant) and isinstance(a.value, str)
    ]


def collect(tests_dir: Path) -> dict[str, list[str]]:
    found: dict[str, list[str]] = defaultdict(list)
    for file in sorted(tests_dir.rglob("test_*.py")):
        tree = ast.parse(file.read_text(encoding="utf-8"), filename=str(file))
        rel = file.relative_to(REPO_ROOT).as_posix()
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name.startswith(
                "test"
            ):
                for i in [i for d in fn.decorator_list for i in _ids(d)]:
                    found[i].append(f"{rel}::{fn.name}")
    return found


def problems(data: dict[str, Any], tests: dict[str, list[str]]) -> list[str]:
    out = []
    known = {s["id"] for s in data["scenarios"]}
    sectors = {s["key"] for s in data["sectors"]}
    out += [f"marker names unknown scenario {i}" for i in sorted(set(tests) - known)]
    if len(known) != len(data["scenarios"]):
        out.append("a scenario ID is listed twice")
    for s in data["scenarios"]:
        if s["status"] not in STATUS_DE:
            out.append(f"{s['id']}: unknown status {s['status']}")
        if s["sector"] not in sectors:
            out.append(f"{s['id']}: unknown sector {s['sector']}")
        if s["status"] in WITH_TEST and not tests.get(s["id"]):
            out.append(f"{s['id']}: called {s['status']} but no test carries its marker")
        if s["status"] != "covered" and not s.get("note"):
            out.append(f"{s['id']}: {s['status']} needs a note saying what is missing")
    return out


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def render(data: dict[str, Any], tests: dict[str, list[str]]) -> str:
    lines = ["# Branchenszenarien", "", *str(data["intro"]).strip().split("\n"), ""]
    lines += ["## Überblick", "", "| Branche | " + " | ".join(STATUS_DE.values()) + " | Summe |"]
    lines.append("|---|" + "---:|" * (len(STATUS_DE) + 1))
    total: Counter[str] = Counter()
    for sec in data["sectors"]:
        rows = [s for s in data["scenarios"] if s["sector"] == sec["key"]]
        n = Counter(s["status"] for s in rows)
        total += n
        counts = " | ".join(str(n[k]) for k in STATUS_DE)
        lines.append(f"| {sec['title']} | {counts} | {len(rows)} |")
    counts = " | ".join(str(total[k]) for k in STATUS_DE)
    lines += [f"| Summe | {counts} | {sum(total.values())} |", ""]
    for sec in data["sectors"]:
        lines += [f"## {sec['title']}", ""]
        if sec.get("note"):
            lines += [*str(sec["note"]).strip().split("\n"), ""]
        lines += [
            "| ID | Szenario | Erwartetes Verhalten | Grundlage | Rang | Stand "
            "| Test oder Hinweis |",
            "|---|---|---|---|---|---|---|",
        ]
        for s in data["scenarios"]:
            if s["sector"] != sec["key"]:
                continue
            proof = "<br>".join(f"`{t}`" for t in tests.get(s["id"], []))
            if s.get("note"):
                proof = (proof + "<br>" if proof else "") + _cell(s["note"])
            lines.append(
                f"| {s['id']} | {_cell(s['case'])} | {_cell(s['expect'])} | {_cell(s['basis'])}"
                f" | {s['prio']} | {STATUS_DE.get(s['status'], s['status'])} | {proof} |"
            )
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data, tests = load(), collect(REPO_ROOT / "tests")
    found = problems(data, tests)
    text = render(data, tests)
    if args.check:
        if not OVERVIEW.exists() or OVERVIEW.read_text(encoding="utf-8") != text:
            found.append(f"{OVERVIEW.relative_to(REPO_ROOT)} is out of date: run make sectors")
    else:
        OVERVIEW.write_text(text, encoding="utf-8")
    for p in found:
        print(f"sectors: {p}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
