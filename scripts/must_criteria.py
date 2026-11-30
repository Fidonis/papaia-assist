"""Every MUSS criterion of the module to a test and a passing run (ASS-40).

Reads the criterion register ``docs/must-criteria.yaml`` and collects the
criterion ids every test under ``tests/`` cites (static scan, no test run).
A test cites an id that appears

* in its own source: decorators, name (``test_ass_05_a3_...``), docstring,
  comments and body;
* in the comment block directly above it, or in the section it stands in (a
  module-level comment between dashed lines, or ``# --- <text> ---``);
* in the docstring of its class or of its module.

Ranges and lists are read as written: ``ASS-16-A1..A3``, ``ASS-22-A9/A10``.
Writes ``docs/must-criteria.md``: criterion, tests, run.

``--check`` fails when the table is out of date, when the register is not
well formed, or when a criterion has no citing test in the selection of
``make test`` (the CI job "Tests"); tests of other suites are listed but do
not count. ``--junit FILE`` (repeatable) reads the reports of that run and
fails when a criterion has no cited test that passed, or when a cited test
failed, errored or was skipped. Nothing else passes: there is no deviation,
deferral or waiver entry.

Usage: uv run python scripts/must_criteria.py [--check] [--junit report.xml ...]
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
import xml.etree.ElementTree as ET  # noqa: S405 - reports this run wrote itself
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTER = REPO_ROOT / "docs" / "must-criteria.yaml"
TABLE = REPO_ROOT / "docs" / "must-criteria.md"
TESTS = REPO_ROOT / "tests"

# Suites outside `make test` (Makefile: test); their tests run elsewhere.
ELSEWHERE = frozenset({"live", "model", "registry", "roundtrip", "core"})
RUN = "CI job `Tests` (`make test`)"

_REQ = re.compile(r"ASS-\d{2}")
_CRIT = re.compile(r"A[1-9]\d?")
# One id, then more criteria of the same requirement: `/A10`, `, A3`, `..A5`.
_CITE = re.compile(r"\bASS-(\d{2})-A(\d+)((?:\s*(?:/|,|\.\.|…|–)\s*A\d+)*)")
_MORE = re.compile(r"(/|,|\.\.|…|–)\s*A(\d+)")
_NAME = re.compile(r"ass_(\d{2})_a(\d+)")
_DASHES = re.compile(r"#\s*-{3,}\s*$")
_INLINE = re.compile(r"#\s*-{2,}\s+(.+?)\s*-*\s*$")


class RegisterError(ValueError):
    """The register is not exactly requirement ids with their criteria."""


def load_register(path: Path = REGISTER) -> list[str]:
    """The criterion ids of the register, in order."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"requirements"}:
        raise RegisterError("the register holds exactly the key `requirements`")
    reqs = data["requirements"]
    if not isinstance(reqs, dict) or not reqs:
        raise RegisterError("`requirements` maps requirement ids to criteria")
    out: list[str] = []
    for req, crits in reqs.items():
        if not isinstance(req, str) or not _REQ.fullmatch(req):
            raise RegisterError(f"not a requirement id: {req!r}")
        if not isinstance(crits, list) or not crits:
            raise RegisterError(f"{req}: a non-empty list of criteria")
        for c in crits:
            if not isinstance(c, str) or not _CRIT.fullmatch(c):
                raise RegisterError(f"{req}: not a criterion: {c!r}")
            cid = f"{req}-{c}"
            if cid in out:
                raise RegisterError(f"{cid} is listed twice")
            out.append(cid)
    return out


def cited(text: str) -> set[str]:
    """The criterion ids a text names, with ranges and lists expanded."""
    out: set[str] = set()
    for m in _CITE.finditer(text):
        req, first = m.group(1), int(m.group(2))
        out.add(f"ASS-{req}-A{first}")
        last = first
        for sep, num in _MORE.findall(m.group(3)):
            n = int(num)
            if sep in ("..", "…", "–"):
                out |= {f"ASS-{req}-A{k}" for k in range(last, n + 1)}
            else:
                out.add(f"ASS-{req}-A{n}")
            last = n
    for req, num in _NAME.findall(text):
        out.add(f"ASS-{req}-A{int(num)}")
    return out


@dataclass
class Test:
    node: str
    ids: set[str] = field(default_factory=set)
    elsewhere: bool = False


def _marks(decorators: list[ast.expr]) -> set[str]:
    names = set()
    for d in decorators:
        node = d.func if isinstance(d, ast.Call) else d
        if isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


def _module_marks(tree: ast.Module) -> set[str]:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets
        ):
            values = node.value.elts if isinstance(node.value, ast.List) else [node.value]
            return _marks(values)
    return set()


def _sections(lines: list[str]) -> dict[int, str]:
    """Line number (1-based) to the text of the module-level section starting there."""
    out: dict[int, str] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        if _DASHES.match(line):
            j = i + 1
            text = []
            while j < len(lines) and lines[j].startswith("#") and not _DASHES.match(lines[j]):
                text.append(lines[j])
                j += 1
            if j < len(lines) and _DASHES.match(lines[j]) and text:
                out[i + 1] = "\n".join(text)
                i = j + 1
                continue
        elif (m := _INLINE.match(line)) and not line.startswith(" "):
            out[i + 1] = m.group(1)
        i += 1
    return out


def _above(lines: list[str], start: int) -> str:
    """The comment block directly above line `start` (1-based)."""
    out = []
    k = start - 2
    while k >= 0 and lines[k].strip().startswith("#") and not _DASHES.match(lines[k].strip()):
        out.append(lines[k])
        k -= 1
    return "\n".join(reversed(out))


@dataclass(frozen=True)
class _Module:
    rel: str
    lines: list[str]
    sections: list[tuple[int, str]]

    def section_at(self, line: int) -> str:
        text = ""
        for at, body in self.sections:
            if at >= line:
                break
            text = body
        return text


def _visit(
    found: list[Test],
    module: _Module,
    nodes: list[ast.stmt],
    *,
    prefix: str,
    inherited: set[str],
    marks: set[str],
) -> None:
    for node in nodes:
        if isinstance(node, ast.ClassDef):
            _visit(
                found,
                module,
                node.body,
                prefix=f"{prefix}{node.name}::",
                inherited=inherited | cited(ast.get_docstring(node) or ""),
                marks=marks | _marks(node.decorator_list),
            )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
            node.name.startswith("test")
        ):
            start = min([d.lineno for d in node.decorator_list] + [node.lineno])
            own = "\n".join(module.lines[start - 1 : node.end_lineno])
            ids = (
                inherited
                | cited(own)
                | cited(_above(module.lines, start))
                | cited(module.section_at(start))
            )
            every = marks | _marks(node.decorator_list)
            node_id = f"{module.rel}::{prefix}{node.name}"
            found.append(Test(node_id, ids, bool(every & ELSEWHERE)))


def collect(tests_dir: Path = TESTS, root: Path = REPO_ROOT) -> list[Test]:
    found: list[Test] = []
    for file in sorted(tests_dir.rglob("test_*.py")):
        rel = file.relative_to(root).as_posix()
        src = file.read_text(encoding="utf-8")
        lines = src.splitlines()
        tree = ast.parse(src, filename=rel)
        module = _Module(rel, lines, sorted(_sections(lines).items()))
        _visit(
            found,
            module,
            tree.body,
            prefix="",
            inherited=cited(ast.get_docstring(tree) or ""),
            marks=_module_marks(tree),
        )
    return found


def by_criterion(criteria: list[str], tests: list[Test]) -> dict[str, list[Test]]:
    out: dict[str, list[Test]] = {c: [] for c in criteria}
    for t in tests:
        for cid in t.ids:
            if cid in out:
                out[cid].append(t)
    return out


def render(criteria: list[str], links: dict[str, list[Test]]) -> str:
    lines = [
        "# MUSS criteria to tests",
        "",
        "Every MUSS criterion of the module, the tests that cite it and the run that",
        "proves it. Generated by `make must-criteria` from `docs/must-criteria.yaml`",
        "and the citations in the tests; do not edit by hand.",
        "",
        "A test counts when it runs in `make test`, the CI job `Tests`. That job",
        "writes a JUnit report, and `make check-must-run` fails unless every",
        "criterion has a cited test that passed and no cited test failed or was",
        "skipped. Tests of the live, model, registry, round-trip and core suites are",
        "listed in italics; they run in their own jobs and do not count here. There",
        "are no deviation or deferral entries.",
        "",
        f"Criteria: {len(criteria)}.",
        "",
        "| Criterion | Tests | Run |",
        "| --- | --- | --- |",
    ]
    for cid in criteria:
        here = sorted(t.node for t in links[cid] if not t.elsewhere)
        other = sorted(t.node for t in links[cid] if t.elsewhere)
        cells = [f"`{n}`" for n in here] + [f"*`{n}`*" for n in other]
        run = RUN if here else "–"
        lines.append(f"| {cid} | {'<br>'.join(cells) if cells else '–'} | {run} |")
    return "\n".join(lines) + "\n"


def _junit_node(case: ET.Element, root: Path) -> str | None:
    """`path::Class::name` of a JUnit test case, without parameters."""
    classname, name = case.get("classname", ""), case.get("name", "")
    if not classname or not name:
        return None
    parts = classname.split(".")
    for cut in range(len(parts), 0, -1):
        path = Path(*parts[:cut]).with_suffix(".py")
        if (root / path).is_file():
            inner = parts[cut:]
            return "::".join([path.as_posix(), *inner, name.split("[", 1)[0]])
    return None


def read_junit(paths: list[Path], root: Path = REPO_ROOT) -> dict[str, set[str]]:
    """Node id to the outcomes of its cases: passed, failed, skipped."""
    out: dict[str, set[str]] = defaultdict(set)
    for path in paths:
        tree = ET.parse(path)  # noqa: S314 - a report of this run
        for case in tree.iter("testcase"):
            node = _junit_node(case, root)
            if node is None:
                continue
            if case.find("failure") is not None or case.find("error") is not None:
                out[node].add("failed")
            elif case.find("skipped") is not None:
                out[node].add("skipped")
            else:
                out[node].add("passed")
    return out


def run_errors(links: dict[str, list[Test]], outcomes: dict[str, set[str]]) -> list[str]:
    errors = []
    for cid, tests in links.items():
        here = [t.node for t in tests if not t.elsewhere]
        passed = [n for n in here if outcomes.get(n) == {"passed"}]
        bad = sorted(n for n in here if outcomes.get(n, set()) - {"passed"})
        if bad:
            errors.append(f"{cid}: cited tests did not pass: {', '.join(bad)}")
        elif not passed:
            errors.append(f"{cid}: no cited test passed in the given run")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--junit", action="append", type=Path, default=[])
    args = parser.parse_args(argv)

    errors: list[str] = []
    try:
        criteria = load_register()
    except (RegisterError, yaml.YAMLError) as exc:
        print(f"must-criteria: {exc}", file=sys.stderr)
        return 1
    links = by_criterion(criteria, collect())
    errors += [
        f"{c}: no test of `make test` cites it"
        for c, ts in links.items()
        if not any(not t.elsewhere for t in ts)
    ]
    table = render(criteria, links)
    if args.check or args.junit:
        if not TABLE.exists() or TABLE.read_text(encoding="utf-8") != table:
            errors.append(f"{TABLE.relative_to(REPO_ROOT)} is out of date (make must-criteria)")
    else:
        TABLE.write_text(table, encoding="utf-8")
    if args.junit:
        missing = [p for p in args.junit if not p.is_file()]
        if missing:
            errors.append(f"no report: {', '.join(map(str, missing))}")
        else:
            errors += run_errors(links, read_junit(args.junit))
    if errors:
        print("must-criteria check failed:", file=sys.stderr)
        print("\n".join(f"  {e}" for e in errors), file=sys.stderr)
        return 1
    count = sum(len(ts) for ts in links.values())
    what = "passed in the given run" if args.junit else "cited"
    print(f"must-criteria: {len(criteria)} criteria, {count} test links, all {what}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
