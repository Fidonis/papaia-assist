"""Dependency and image scan: fixable high and critical findings fail (ASS-40-A5, OP-10).

`make vulns` scans uv.lock and the image's runtime lock and hands the report to
scripts/vuln_gate.py; `make image-scan` scans the built image and every pinned
image. Both fail on a fixable finding of severity high or critical and accept
a finding only through security/exceptions.yaml, with a reason and an end at
most 90 days ahead. The fixture is a trimmed report of the scanner over a lock
with two known findings (tests/data/vulns/osv-report.json): urllib3 2.5.0 with
a fixable high one, jinja2 2.10.1 with a fixable medium one.
"""

from __future__ import annotations

import copy
import datetime
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import vuln_gate as vg
import yaml

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "tests" / "data" / "vulns" / "osv-report.json"
TODAY = datetime.date(2026, 11, 24)
HIGH_ID = "GHSA-qccp-gfcp-xxvc"
ACCEPTED = {
    "id": HIGH_ID,
    "purls": ["pkg:pypi/urllib3"],
    "statement": "The affected redirect handling is not reachable from the assistant's calls.",
    "expired_at": "2027-01-15",
}


def _report() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(REPORT.read_text(encoding="utf-8"))
    return data


def _group(report: dict[str, Any], name: str) -> dict[str, Any]:
    (package,) = [p for p in report["results"][0]["packages"] if p["package"]["name"] == name]
    (group,) = package["groups"]
    return dict(group)


def _makefile() -> str:
    return (ROOT / "Makefile").read_text(encoding="utf-8")


def _recipe(target: str) -> str:
    match = re.search(rf"^{target}:.*\n((?:\t.*\n)+)", _makefile(), re.M)
    assert match, target
    return match.group(1)


@pytest.mark.req("OP-10")
def test_the_known_fixable_high_finding_fails_the_gate() -> None:
    blocking, listed = vg.gate(_report(), None, TODAY)
    assert len(blocking) == 1
    assert "pkg:pypi/urllib3@2.5.0" in blocking[0] and HIGH_ID in blocking[0]
    assert "fixed in 2.7.0" in blocking[0]
    # The medium one is listed, not blocking.
    assert [line for line in listed if "pkg:pypi/jinja2" in line and "below high" in line]


@pytest.mark.req("OP-10")
def test_the_gate_exits_red_on_the_fixture_and_green_with_a_reasoned_exception(
    tmp_path: Path,
) -> None:
    def run(exceptions: object) -> subprocess.CompletedProcess[str]:
        path = tmp_path / "exceptions.yaml"
        path.write_text(yaml.safe_dump(exceptions), encoding="utf-8")
        return subprocess.run(  # noqa: S603 - the gate of this repository, fixed arguments
            [
                sys.executable,
                str(ROOT / "scripts" / "vuln_gate.py"),
                str(REPORT),
                "--exceptions",
                str(path),
                "--today",
                TODAY.isoformat(),
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    red = run({"vulnerabilities": []})
    assert red.returncode == 1, red.stdout + red.stderr
    assert f"FAIL fixable: pkg:pypi/urllib3@2.5.0 PYSEC-2026-141/{HIGH_ID}" in red.stderr
    green = run({"vulnerabilities": [ACCEPTED]})
    assert green.returncode == 0, green.stdout + green.stderr
    assert "accepted in security/exceptions.yaml" in green.stdout


@pytest.mark.req("OP-10")
@pytest.mark.parametrize(
    ("change", "blocks"),
    [
        ({"expired_at": "2026-11-23"}, True),  # ended yesterday
        ({"purls": ["pkg:pypi/requests"]}, True),  # another package
        ({"id": "GHSA-g3rq-g295-4j3m"}, True),  # another finding
        ({"purls": ["pkg:pypi/urllib3@2.5.0"]}, False),  # the purl with its version
    ],
)
def test_an_exception_holds_only_for_its_finding_package_and_time(
    change: dict[str, Any], blocks: bool
) -> None:
    entry = {**ACCEPTED, **change}
    blocking, _ = vg.gate(_report(), {"vulnerabilities": [entry]}, TODAY)
    assert bool([b for b in blocking if "fixable" in b]) is blocks


@pytest.mark.req("OP-10")
@pytest.mark.parametrize(
    "change",
    [
        {"statement": "ok"},
        {"expired_at": "2027-06-01"},
        {"expired_at": None},
        {"purls": None},
    ],
)
def test_an_exception_without_reason_scope_or_near_end_fails_the_gate(
    change: dict[str, Any],
) -> None:
    entry = {k: v for k, v in {**ACCEPTED, **change}.items() if v is not None}
    blocking, _ = vg.gate(_report(), {"vulnerabilities": [entry]}, TODAY)
    assert any("security/exceptions.yaml" in b for b in blocking), blocking


@pytest.mark.req("OP-10")
def test_without_a_fix_or_below_high_a_finding_is_listed_and_passes() -> None:
    report = _report()
    for package in report["results"][0]["packages"]:
        for vuln in package["vulnerabilities"]:
            for affected in vuln["affected"]:
                for rng in affected["ranges"]:
                    rng["events"] = [e for e in rng["events"] if "fixed" not in e]
    blocking, listed = vg.gate(report, None, TODAY)
    assert blocking == []
    assert any("no fix yet" in line and "urllib3" in line for line in listed)


@pytest.mark.req("OP-10")
def test_a_critical_and_an_unscored_fixable_finding_fail() -> None:
    for score in ("9.8", "", None):
        report = copy.deepcopy(_report())
        for package in report["results"][0]["packages"]:
            package["groups"][0]["max_severity"] = score
        blocking, _ = vg.gate(report, None, TODAY)
        assert len(blocking) == 2, (score, blocking)  # noqa: PLR2004


@pytest.mark.req("OP-10")
@pytest.mark.parametrize("report", [{}, {"results": None}, [], {"results": [{"packages": [{}]}]}])
def test_a_report_that_is_not_the_scanners_is_refused(report: object) -> None:
    with pytest.raises(vg.ReportError):
        vg.gate(report, None, TODAY)


@pytest.mark.req("OP-10")
def test_the_fixture_is_the_scanners_report_shape() -> None:
    report = _report()
    assert _group(report, "urllib3")["max_severity"] == "8.2"
    assert _group(report, "jinja2")["max_severity"] == "6.9"


@pytest.mark.req("OP-10")
def test_make_vulns_hands_the_report_to_the_gate_and_stops_on_a_scanner_error() -> None:
    recipe = _recipe("vulns")
    assert "$(OSV_SCANNER_IMAGE)" in recipe
    assert "--format json" in recipe
    assert "--lockfile uv.lock --lockfile docker/assist/requirements.txt" in recipe
    # Exit 1 of the scanner means findings, which the gate judges; anything else stops.
    assert re.search(r"-ne 0 && \$\$status -ne 1", recipe)
    assert "scripts/vuln_gate.py" in recipe
    # The scanner runs as the calling user without capabilities, the locks read-only.
    assert '--user "$$(id -u):$$(id -g)"' in recipe
    assert "--cap-drop ALL" in recipe
    assert recipe.count(":ro") >= 2  # noqa: PLR2004


@pytest.mark.req("OP-10")
def test_the_image_scan_writes_the_whole_report_and_the_gate_decides() -> None:
    # Fixable high and critical findings fail in scripts/scan_gate.py; the
    # scanner drops nothing before the decision (tests/repo/test_scan_gate.py).
    report = re.search(r"^TRIVY_REPORT := (.*)$", _makefile(), re.M)
    assert report
    flags = report.group(1)
    assert "--format json" in flags
    for dropped in ("--severity", "--ignore-unfixed", "--exit-code", "--ignorefile"):
        assert dropped not in flags, dropped
    assert "scripts/scan_gate.py" in _makefile()


@pytest.mark.req("OP-10")
def test_the_listed_lines_go_to_the_report_file(tmp_path: Path) -> None:
    listed = tmp_path / "out" / "vuln-gate.txt"
    status = vg.main(
        [
            str(REPORT),
            "--exceptions",
            str(tmp_path / "none.yaml"),
            "--today",
            TODAY.isoformat(),
            "--listed",
            str(listed),
        ]
    )
    assert status == 1
    lines = listed.read_text(encoding="utf-8").splitlines()
    # The medium jinja2 finding is listed; the fixable high one fails and is named too.
    assert any(line.startswith("below high: pkg:pypi/jinja2@2.10.1") for line in lines)
    assert any(line.startswith("FAIL fixable: pkg:pypi/urllib3@2.5.0") for line in lines)


@pytest.mark.req("OP-10")
def test_make_vulns_keeps_the_listed_lines_for_the_report_artifact() -> None:
    assert "--listed $(VULN_OUT)/vuln-gate.txt" in _recipe("vulns")
    assert re.search(r"^VULN_OUT \?= dist/vulns$", _makefile(), re.M)


@pytest.mark.req("OP-10")
def test_a_third_party_image_entry_waives_no_lock_file_finding() -> None:
    entry = {
        "id": HIGH_ID,
        "image": f"docker.io/library/postgres:18.7@sha256:{'a' * 64}",
        "package": "urllib3",
        "statement": "Debian fix available, upstream image not rebuilt yet",
        "added": "2026-11-20",
        "expires": "2026-12-04",
        "countersignature": "pending",
    }
    pinned = [entry["image"]]
    blocking, _ = vg.gate(_report(), {"vulnerabilities": [entry]}, TODAY, pinned=pinned)
    assert len(blocking) == 1
    assert blocking[0].startswith(f"fixable: pkg:pypi/urllib3@2.5.0 PYSEC-2026-141/{HIGH_ID}")


@pytest.mark.req("OP-10")
def test_the_scanners_are_pinned_by_digest() -> None:
    for tool in ("OSV_SCANNER_IMAGE", "TRIVY_IMAGE"):
        value = re.search(rf"^{tool} \?= (\S+)$", _makefile(), re.M)
        assert value, tool
        assert re.fullmatch(r"[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}", value.group(1)), (
            tool
        )


@pytest.mark.req("OP-10")
def test_the_ci_job_of_the_lock_files_has_the_gates_tool_chain() -> None:
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    steps = ci["jobs"]["vulnerabilities"]["steps"]
    uses = [str(s.get("uses", "")) for s in steps]
    assert any(u.startswith("astral-sh/setup-uv@") for u in uses)
    runs = [str(s.get("run", "")) for s in steps]
    assert "uv sync --locked" in runs
    assert runs[-1] == "make vulns"
