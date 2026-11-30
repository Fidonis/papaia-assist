"""Gate over the dependency scan of the lock files (ASS-40-A5, PLT-36).

Reads the JSON report of the scanner (`make vulns`: uv.lock and the image's
runtime lock docker/assist/requirements.txt) and the accepted findings of
security/exceptions.yaml, the file the image scan reads as well. A finding
fails the gate when it is high or critical (CVSS base score 7.0 or more, or no
score at all) and a fixed version exists, unless an exception names one of its
ids, scopes the package by its purl and has not ended. A finding without a fix,
or below high, is listed and passes. An exception file that is not scoped,
reasoned and limited to 90 days fails the gate, and so does a report that is
not the scanner's. ``--listed FILE`` writes every listed and every blocking
line to FILE as well, for the report artifact of the image workflow
(docs/images.md); the rule does not change. An entry for a third-party image
(``image``) concerns the image scan only and never waives a lock file finding.

Usage: uv run --locked python scripts/vuln_gate.py REPORT [--exceptions FILE]
       [--today YYYY-MM-DD] [--listed FILE]
Exit codes: 0 pass, 1 blocking findings or a broken exception file, 2 unreadable report.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from release_images import (
    EXCEPTIONS_PATH,
    ImageError,
    exception_problems,
    foreign_refs,
    load_config,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
HIGH = 7.0
MAX_REPORT_BYTES = 64 * 1024 * 1024


class ReportError(ValueError):
    """The report is not a JSON report of the scanner."""


@dataclass(frozen=True)
class Finding:
    """One group of aliases for one package of one lock file."""

    source: str
    purl: str
    version: str
    ids: tuple[str, ...]
    score: float | None
    fixed: tuple[str, ...]

    @property
    def high(self) -> bool:
        # A finding the database gives no score is taken as high: unknown is not harmless.
        return self.score is None or self.score >= HIGH

    def describe(self) -> str:
        score = "no score" if self.score is None else f"score {self.score:.1f}"
        fix = f"fixed in {', '.join(self.fixed)}" if self.fixed else "no fix"
        return f"{self.purl}@{self.version} {'/'.join(self.ids)} ({score}, {fix}) in {self.source}"


def _base_purl(purl: str) -> str:
    """`pkg:pypi/name@1.0` and `pkg:pypi/name` alike: the package without its version."""
    return purl.split("@", 1)[0].split("?", 1)[0].lower()


def _score(raw: object) -> float | None:
    if raw in (None, ""):
        return None
    try:
        return float(str(raw))
    except ValueError:
        raise ReportError(f"max_severity {raw!r} is not a score") from None


def _fixed(vulns: Iterable[Mapping[str, Any]], ids: set[str], name: str) -> tuple[str, ...]:
    out: set[str] = set()
    for vuln in vulns:
        if vuln.get("id") not in ids:
            continue
        for affected in vuln.get("affected") or []:
            package = affected.get("package") or {}
            if str(package.get("name", "")).lower() != name.lower():
                continue
            for rng in affected.get("ranges") or []:
                out |= {str(e["fixed"]) for e in rng.get("events") or [] if e.get("fixed")}
    return tuple(sorted(out))


def findings(report: object) -> list[Finding]:
    """Every group of the report, with its score and the versions that fix it."""
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ReportError("no 'results' list: not a JSON report of the scanner")
    out: list[Finding] = []
    for result in report["results"]:
        source = str((result.get("source") or {}).get("path", "?"))
        for entry in result.get("packages") or []:
            package = entry.get("package") or {}
            name, version = str(package.get("name", "")), str(package.get("version", ""))
            ecosystem = str(package.get("ecosystem", "")).lower()
            purl = _base_purl(str(package.get("purl") or f"pkg:{ecosystem}/{name}"))
            if not name:
                raise ReportError(f"a package without a name in {source}")
            vulns = entry.get("vulnerabilities") or []
            for group in entry.get("groups") or []:
                ids = tuple(str(i) for i in group.get("ids") or [])
                if not ids:
                    raise ReportError(f"a group without ids for {purl}")
                every = set(ids) | {str(a) for a in group.get("aliases") or []}
                out.append(
                    Finding(
                        source=source,
                        purl=purl,
                        version=version,
                        ids=ids,
                        score=_score(group.get("max_severity")),
                        fixed=_fixed(vulns, every, name),
                    )
                )
    return out


def _date(value: object) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return None
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError:
        return None


def excepted(finding: Finding, entries: Iterable[Mapping[str, Any]], today: datetime.date) -> bool:
    """An exception that names one id of the finding and its package, and has not ended."""
    for entry in entries:
        end = _date(entry.get("expired_at"))
        if end is None or end < today:
            continue
        if str(entry.get("id")) not in finding.ids:
            continue
        if finding.purl in {_base_purl(str(p)) for p in entry.get("purls") or []}:
            return True
    return False


def gate(
    report: object,
    exceptions: object,
    today: datetime.date,
    *,
    pinned: Collection[str] = (),
) -> tuple[list[str], list[str]]:
    """Blocking lines and listed lines; ``pinned``: the third-party images the delivery pins."""
    blocking = list(exception_problems(exceptions, today, pinned=pinned))
    entries = exceptions.get("vulnerabilities") or [] if isinstance(exceptions, dict) else []
    listed: list[str] = []
    for finding in findings(report):
        if not finding.high:
            listed.append(f"below high: {finding.describe()}")
        elif not finding.fixed:
            listed.append(f"no fix yet: {finding.describe()}")
        elif excepted(finding, entries, today):
            listed.append(f"accepted in {EXCEPTIONS_PATH}: {finding.describe()}")
        else:
            blocking.append(f"fixable: {finding.describe()}")
    return blocking, listed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("--exceptions", type=Path, default=REPO_ROOT / EXCEPTIONS_PATH)
    parser.add_argument("--today", type=datetime.date.fromisoformat, default=None)
    parser.add_argument("--listed", type=Path, default=None, help="also write the lines here")
    args = parser.parse_args(argv)
    today = args.today or datetime.datetime.now(tz=datetime.UTC).date()
    try:
        if args.report.stat().st_size > MAX_REPORT_BYTES:
            raise ReportError("report is larger than 64 MiB")
        report = json.loads(args.report.read_text(encoding="utf-8"))
        exceptions = (
            yaml.safe_load(args.exceptions.read_text(encoding="utf-8"))
            if args.exceptions.is_file()
            else None
        )
        blocking, listed = gate(
            report, exceptions, today, pinned=foreign_refs(REPO_ROOT, load_config(REPO_ROOT))
        )
    except (OSError, ValueError, yaml.YAMLError, ImageError) as exc:
        print(f"vuln-gate: {exc}", file=sys.stderr)
        return 2
    if args.listed is not None:
        lines = [*listed, *(f"FAIL {line}" for line in blocking)]
        args.listed.parent.mkdir(parents=True, exist_ok=True)
        args.listed.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    for line in listed:
        print(f"vuln-gate: {line}")
    for line in blocking:
        print(f"vuln-gate: FAIL {line}", file=sys.stderr)
    print(f"vuln-gate: {len(blocking)} blocking, {len(listed)} listed")
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
