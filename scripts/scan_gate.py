"""Gate of the image scan (ASS-40-A5, PLT-36-A4, PLT-36-A9; docs/images.md).

``make image-scan`` lets the scanner (Trivy) write its complete JSON report per
image and platform (every severity, fixed and not fixed) and hands all reports
to this gate, which decides:

- a "critical" or "high" finding with a fixed version fails, unless an entry of
  ``security/exceptions.yaml`` covers it: for a third-party image only an entry
  for exactly the scanned digest and package of at most 14 days, for the own
  image an entry with ``paths`` or ``purls`` (at most 90 days);
- a "critical" or "high" finding without a fixed version passes and is listed
  in ``no-fix.txt``, in the output and in the step summary;
- "medium", "low" and "unknown" are counted, not gated.

An expired or wider entry, and an entry that covers only findings without a
fix, fail the run. Titles and descriptions of the report are never printed.

Usage::

    scan_gate.py --out DIR --scan KIND IMAGE PLATFORM REPORT [--scan ...]

``KIND`` is ``own`` (an image built here, ``IMAGE`` its name with version and
digest) or ``foreign`` (``IMAGE`` one of the references the add-on pins).
Exit 0: passed; 1: blocked; 2: a report or a scan that cannot be read.

Standard library and PyYAML only.
"""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import release_images as ri
import yaml

GATED = ("CRITICAL", "HIGH")
COUNTED = ("MEDIUM", "LOW", "UNKNOWN")
KINDS = ("own", "foreign")
NO_FIX_FILE = "no-fix.txt"
SUMMARY_FILE = "summary.md"
SUMMARY_VARIABLE = "GITHUB_STEP_SUMMARY"
_MAX_REPORT = 256 * 1024 * 1024
_MAX_PURL = 500
SCHEMA_VERSION = 2
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")
_TEXT = re.compile(r"^[^\s]{1,200}$")
# A fix in several release lines (Go): the first fixed version of each line,
# comma separated, for example "1.24.13, 1.25.7".
_FIXED = re.compile(r"^[^\s,]{1,100}(?:, [^\s,]{1,100}){0,9}$")


class GateError(Exception):
    """A report or a scan the gate cannot decide on."""


@dataclass(frozen=True)
class Scan:
    kind: str
    image: str
    platform: str
    report: Path


@dataclass(frozen=True)
class Finding:
    id: str
    package: str
    installed: str
    fixed: str
    severity: str
    purl: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class OwnEntry:
    """An entry for the own image (``paths`` or ``purls``)."""

    id: str
    paths: tuple[str, ...]
    purls: tuple[str, ...]
    expired_at: datetime.date

    def covers(self, scan: Scan, finding: Finding, today: datetime.date) -> bool:
        if scan.kind != "own" or finding.id != self.id or today > self.expired_at:
            return False
        if finding.purl and _bare_purl(finding.purl) in self.purls:
            return True
        return any(fnmatch.fnmatchcase(path, glob) for path in finding.paths for glob in self.paths)

    @property
    def label(self) -> str:
        return f"{self.id} until {self.expired_at}"


@dataclass(frozen=True)
class ImageEntry:
    """A time-boxed entry for one fixable finding of one third-party digest."""

    id: str
    image: str
    package: str
    expires: datetime.date

    def covers(self, scan: Scan, finding: Finding, today: datetime.date) -> bool:
        return (
            scan.kind == "foreign"
            and finding.id == self.id
            and finding.package == self.package
            and today <= self.expires
            and ri.pinned_match(self.image, [scan.image]) is not None
        )

    @property
    def label(self) -> str:
        return f"{self.id} {self.package} until {self.expires}"


Entry = OwnEntry | ImageEntry


@dataclass
class Outcome:
    failing: list[tuple[Scan, Finding]] = field(default_factory=list)
    excepted: list[tuple[Scan, Finding, Entry]] = field(default_factory=list)
    no_fix: list[tuple[Scan, Finding]] = field(default_factory=list)
    counts: dict[tuple[str, str], Counter[str]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failing and not self.problems


# --- report ---------------------------------------------------------------------


def _bare_purl(purl: str) -> str:
    """``pkg:type/namespace/name`` without version, qualifiers and subpath."""
    return re.split(r"[@?#]", purl, maxsplit=1)[0]


def _text(value: object, what: str, where: str, *, empty: bool = False) -> str:
    if value is None and empty:
        return ""
    if not isinstance(value, str) or not (_TEXT.match(value) or (empty and value == "")):
        raise GateError(f"{where}: {what} is not a single word of at most 200 characters")
    return value


def _fixed(value: object, where: str) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not _FIXED.match(value):
        raise GateError(f"{where}: FixedVersion is not a version or a comma separated list of them")
    return value


def _finding(raw: object, target: object, where: str) -> Finding:
    if not isinstance(raw, dict):
        raise GateError(f"{where}: a finding is not a table")
    vid = raw.get("VulnerabilityID")
    if not isinstance(vid, str) or not _ID.match(vid):
        raise GateError(f"{where}: VulnerabilityID names no finding")
    severity = raw.get("Severity")
    if severity not in GATED + COUNTED:
        raise GateError(f"{where}: {vid}: unknown severity")
    identifier = raw.get("PkgIdentifier") or {}
    purl = identifier.get("PURL", "") if isinstance(identifier, dict) else None
    if not isinstance(purl, str) or len(purl) > _MAX_PURL:
        raise GateError(f"{where}: {vid}: PkgIdentifier.PURL is not a text")
    paths = [raw.get("PkgPath"), target]
    return Finding(
        id=vid,
        package=_text(raw.get("PkgName"), "PkgName", where),
        installed=_text(raw.get("InstalledVersion"), "InstalledVersion", where, empty=True),
        fixed=_fixed(raw.get("FixedVersion"), where),
        severity=str(severity),
        purl=purl,
        paths=tuple(path for path in paths if isinstance(path, str) and path),
    )


def _load(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > _MAX_REPORT:
            raise GateError(f"{path}: larger than {_MAX_REPORT} bytes")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GateError(f"{path}: no JSON report ({exc.__class__.__name__})") from exc
    if not isinstance(data, dict) or data.get("SchemaVersion") != SCHEMA_VERSION:
        raise GateError(f"{path}: not a report of schema version 2")
    return data


def read_report(scan: Scan) -> list[Finding]:
    """The findings of one report, each once; a report of another shape stops the gate."""
    data = _load(scan.report)
    where = str(scan.report)
    if scan.kind == "foreign" and data.get("ArtifactName") != scan.image:
        raise GateError(f"{where}: the report names another image than {scan.image}")
    config = (data.get("Metadata") or {}).get("ImageConfig") or {}
    arch = config.get("architecture") if isinstance(config, dict) else None
    if arch is not None and f"linux/{arch}" != scan.platform:
        raise GateError(f"{where}: the report is for linux/{arch}, not {scan.platform}")
    results = data.get("Results")
    if not isinstance(results, list) or not results:
        raise GateError(f"{where}: the report lists nothing scanned")
    findings: dict[tuple[str, str, str], Finding] = {}
    for result in results:
        if not isinstance(result, dict):
            raise GateError(f"{where}: a result is not a table")
        found = result.get("Vulnerabilities") or []
        if not isinstance(found, list):
            raise GateError(f"{where}: Vulnerabilities is not a list")
        for raw in found:
            finding = _finding(raw, result.get("Target"), where)
            findings.setdefault((finding.id, finding.package, finding.installed), finding)
    return list(findings.values())


# --- scans and entries ------------------------------------------------------------


def checked_scan(
    scan: Scan, *, pinned: Sequence[str], own: Sequence[str], platforms: Sequence[str]
) -> None:
    """A scan names a known kind, platform and image; else the gate stops."""
    if scan.kind not in KINDS:
        raise GateError(f"{scan.image}: kind must be one of {', '.join(KINDS)}")
    if scan.platform not in platforms:
        raise GateError(f"{scan.image}: platform {scan.platform!r} is not built or scanned")
    if ri.pin_problems(scan.image):
        raise GateError(f"{scan.image}: the scanned image must carry its version and digest")
    if scan.kind == "own" and ri.split_ref(scan.image)[0] not in own:
        raise GateError(f"{scan.image}: not an own image of {ri.CONFIG_PATH}")
    if scan.kind == "foreign" and scan.image not in pinned:
        raise GateError(f"{scan.image}: not pinned by the delivery")


def _day(value: object, where: str) -> datetime.date:
    day = ri.as_date(value)
    if day is None:
        raise GateError(f"{ri.EXCEPTIONS_PATH}: {where} is not a date")
    return day


def entries(data: object) -> list[Entry]:
    """The entries of the exception file that hold their rules; the others waive nothing."""
    found: list[Entry] = []
    if not isinstance(data, dict):
        return found
    for entry in data.get("vulnerabilities") or []:
        if "image" in entry:
            found.append(
                ImageEntry(
                    entry["id"], entry["image"], entry["package"], _day(entry["expires"], "expires")
                )
            )
        else:
            found.append(
                OwnEntry(
                    entry["id"],
                    tuple(entry.get("paths") or ()),
                    tuple(_bare_purl(purl) for purl in entry.get("purls") or ()),
                    _day(entry["expired_at"], "expired_at"),
                )
            )
    return found


def _valid(data: object, today: datetime.date, pinned: Sequence[str]) -> tuple[object, list[str]]:
    """The exception file with only the entries that hold their rules, and the problems."""
    problems = ri.exception_problems(data, today, pinned=pinned)
    if not isinstance(data, dict) or not isinstance(data.get("vulnerabilities") or [], list):
        return None, problems
    kept = [
        entry
        for entry in data.get("vulnerabilities") or []
        if not ri.exception_problems({"vulnerabilities": [entry]}, today, pinned=pinned)
    ]
    return {"vulnerabilities": kept}, problems


# --- decision ---------------------------------------------------------------------


def decide(
    reports: Iterable[tuple[Scan, list[Finding]]], rules: list[Entry], today: datetime.date
) -> Outcome:
    outcome = Outcome()
    covered: dict[Entry, set[str]] = {entry: set() for entry in rules}
    for scan, findings in reports:
        counts = outcome.counts.setdefault((scan.image, scan.platform), Counter())
        for finding in sorted(findings, key=lambda f: (GATED + COUNTED).index(f.severity)):
            if finding.severity not in GATED:
                counts[finding.severity] += 1
                continue
            match = [entry for entry in rules if entry.covers(scan, finding, today)]
            for entry in match:
                covered[entry].add("fixed" if finding.fixed else "no fix")
            if not finding.fixed:
                counts["no fix"] += 1
                outcome.no_fix.append((scan, finding))
            elif match:
                counts["excepted"] += 1
                outcome.excepted.append((scan, finding, match[0]))
            else:
                counts["failing"] += 1
                outcome.failing.append((scan, finding))
    for entry, kinds in covered.items():
        if kinds == {"no fix"}:
            outcome.problems.append(
                f"{ri.EXCEPTIONS_PATH}: {entry.label} covers only findings without a fix; "
                "remove it (the report lists them)"
            )
    return outcome


def run(
    scans: Sequence[Scan],
    exceptions: object,
    *,
    today: datetime.date,
    pinned: Sequence[str],
    own: Sequence[str],
    platforms: Sequence[str],
) -> Outcome:
    """Check the scans, read their reports and decide with the valid entries."""
    for scan in scans:
        checked_scan(scan, pinned=pinned, own=own, platforms=platforms)
    valid, problems = _valid(exceptions, today, pinned)
    outcome = decide([(scan, read_report(scan)) for scan in scans], entries(valid), today)
    outcome.problems[:0] = problems
    return outcome


# --- report files -----------------------------------------------------------------


def _line(scan: Scan, finding: Finding) -> str:
    return " ".join(
        (scan.image, scan.platform, finding.id, finding.package, finding.installed or "-",
         finding.severity)
    )  # fmt: skip


def no_fix_lines(outcome: Outcome) -> list[str]:
    return sorted({_line(scan, finding) for scan, finding in outcome.no_fix})


def summary(outcome: Outcome) -> str:
    rows = [
        "## Image scan",
        "",
        "Critical and high findings with a fix fail; those without a fix are listed in "
        f"`{NO_FIX_FILE}` (artifact `image-scan-reports`) and reviewed monthly (docs/images.md).",
        "",
        "| Image | Platform | Failing | Excepted | Without fix | Medium | Low | Unknown |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (image, platform), counts in outcome.counts.items():
        cells = [counts[key] for key in ("failing", "excepted", "no fix", *COUNTED)]
        rows.append(f"| `{image}` | {platform} | " + " | ".join(map(str, cells)) + " |")
    rows += ["", f"Result: {'passed' if outcome.passed else 'failed'}"]
    rows += [f"- {problem}" for problem in outcome.problems]
    return "\n".join(rows) + "\n"


def write(outcome: Outcome, out: Path) -> str:
    out.mkdir(parents=True, exist_ok=True)
    lines = no_fix_lines(outcome)
    (out / NO_FIX_FILE).write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    text = summary(outcome)
    (out / SUMMARY_FILE).write_text(text, encoding="utf-8")
    target = os.environ.get(SUMMARY_VARIABLE)
    if target:
        with Path(target).open("a", encoding="utf-8") as handle:
            handle.write(text)
    return text


def _print(outcome: Outcome) -> None:
    for scan, finding in outcome.failing:
        print(f"image-scan: FAIL {_line(scan, finding)} fixed in {finding.fixed}")
    for scan, finding, entry in outcome.excepted:
        print(f"image-scan: excepted {_line(scan, finding)} ({entry.label})")
    for line in no_fix_lines(outcome):
        print(f"image-scan: no fix {line}")
    for (image, platform), counts in outcome.counts.items():
        print(
            f"image-scan: {image} {platform}: {counts['failing']} failing, "
            f"{counts['excepted']} excepted, {counts['no fix']} without fix, "
            + ", ".join(f"{counts[key]} {key.lower()}" for key in COUNTED)
        )
    for problem in outcome.problems:
        print(f"image-scan: {problem}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", required=True, help="directory for no-fix.txt and summary.md")
    parser.add_argument(
        "--scan",
        nargs=4,
        action="append",
        required=True,
        metavar=("KIND", "IMAGE", "PLATFORM", "REPORT"),
    )
    args = parser.parse_args(argv)
    root = ri.REPO_ROOT
    try:
        config = ri.load_config(root)
        scans = [
            Scan(kind, image, platform, Path(report)) for kind, image, platform, report in args.scan
        ]
        try:
            exceptions = yaml.safe_load((root / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise GateError(f"{ri.EXCEPTIONS_PATH}: {exc}") from exc
        outcome = run(
            scans,
            exceptions,
            today=datetime.datetime.now(tz=datetime.UTC).date(),
            pinned=ri.foreign_refs(root, config),
            own=[image.name for image in config.images],
            platforms=config.platforms,
        )
    except (GateError, ri.ImageError) as exc:
        print(f"image-scan: {exc}", file=sys.stderr)
        return 2
    _print(outcome)
    write(outcome, Path(args.out))
    return 0 if outcome.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
