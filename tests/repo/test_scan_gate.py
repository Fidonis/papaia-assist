"""Gate of the image scan (ASS-40-A5, PLT-36-A4, PLT-36-A9; docs/images.md).

The scanner writes its complete report; the gate decides. A "critical" or
"high" finding with a fixed version fails, unless a time-boxed entry for that
third-party image digest covers it; one without a fixed version passes and is
listed in no-fix.txt, the output and the step summary. The seeded reports in
tests/data/scan/ are the ones the workflow runs through the gate on every change.
"""

from __future__ import annotations

import copy
import datetime
import json
from pathlib import Path
from typing import Any

import pytest
import release_images as ri
import scan_gate as sg
import yaml

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "data" / "scan"
OWN = "ghcr.io/fidonis/papaia-assist:0.1.0@sha256:" + "0" * 64
DIGEST = "sha256:" + "3" * 64
OTHER = "sha256:" + "4" * 64
DB = f"docker.io/library/postgres:18.7@{DIGEST}"
TODAY = datetime.date(2026, 11, 25)

pytestmark = pytest.mark.req("OP-01", "OP-10")
AMD64 = "linux/amd64"
ARM64 = "linux/arm64"


def _finding(vid: str, package: str, severity: str, fixed: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "VulnerabilityID": vid,
        "PkgName": package,
        "PkgIdentifier": {"PURL": f"pkg:deb/debian/{package}@1.0-1?arch=amd64"},
        "InstalledVersion": "1.0-1",
        "Severity": severity,
        "Title": "SEEDED-TITLE-NOT-PRINTED",
        "Description": "SEEDED-DESCRIPTION-NOT-PRINTED",
    }
    if fixed is not None:
        entry["FixedVersion"] = fixed
    return entry


def _report(name: str, arch: str, *findings: dict[str, Any]) -> dict[str, Any]:
    return {
        "SchemaVersion": 2,
        "ArtifactName": name,
        "Metadata": {"ImageConfig": {"architecture": arch, "os": "linux"}},
        "Results": [{"Target": "x (debian 13.7)", "Vulnerabilities": list(findings)}],
    }


def _write(tmp_path: Path, name: str, data: dict[str, Any]) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


ZSTD_FIXED = "1.5.7+dfsg-1+deb13u1"


def _db_report(tmp_path: Path, arch: str = "amd64") -> sg.Scan:
    data = _report(
        DB,
        arch,
        _finding("CVE-2026-124851", "libzstd1", "HIGH", ZSTD_FIXED),
        _finding("CVE-2026-124851", "zstd", "HIGH", ZSTD_FIXED),
        _finding("CVE-2026-6653", "libxml2", "CRITICAL", None),
    )
    return sg.Scan("foreign", DB, f"linux/{arch}", _write(tmp_path, f"db.{arch}.json", data))


def _entry(package: str, /, **change: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": "CVE-2026-124851",
        "image": DB,
        "package": package,
        "statement": "Debian fix available, upstream image not rebuilt yet",
        "added": datetime.date(2026, 11, 25),
        "expires": datetime.date(2026, 12, 9),
        "countersignature": "pending",
    }
    entry.update(change)
    return {k: v for k, v in entry.items() if v is not None}


def _gate(
    scans: list[sg.Scan], entries: list[dict[str, Any]], today: datetime.date = TODAY
) -> sg.Outcome:
    return sg.run(
        scans,
        {"vulnerabilities": entries},
        today=today,
        pinned=[DB],
        own=["ghcr.io/fidonis/papaia-assist"],
        platforms=(AMD64, ARM64),
    )


def _cli(out: Path, *scans: tuple[str, str, str, Path]) -> list[str]:
    args = ["--out", str(out)]
    for kind, image, platform, report in scans:
        args += ["--scan", kind, image, platform, str(report)]
    return args


# --- the seeded reports (the self test of the workflow runs the same) -------------


def test_a_seeded_fixable_finding_fails_the_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = sg.main(_cli(tmp_path, ("own", OWN, AMD64, FIXTURES / "fixable.json")))
    out = capsys.readouterr().out
    assert status == 1
    for text in ("CVE-2026-990001", "libseeded-critical1", "CVE-2026-990002", "libseeded-high1"):
        assert text in out, text
    # A medium finding is counted, never gated.
    assert "CVE-2026-990005" not in out
    assert (tmp_path / "no-fix.txt").read_text(encoding="utf-8") == ""


def test_a_seeded_finding_without_a_fix_passes_and_is_listed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = sg.main(_cli(tmp_path, ("own", OWN, AMD64, FIXTURES / "no-fix.json")))
    out = capsys.readouterr().out
    assert status == 0
    lines = (tmp_path / "no-fix.txt").read_text(encoding="utf-8").splitlines()
    assert lines == [
        f"{OWN} {AMD64} CVE-2026-990003 libseeded-critical2 1-1 CRITICAL",
        f"{OWN} {AMD64} CVE-2026-990004 libseeded-high2 2-1 HIGH",
    ]
    for line in lines:
        assert out.count(line) == 1, line
    # Low findings are counted, not listed.
    assert "CVE-2026-990006" not in out


def test_titles_and_descriptions_are_never_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    sg.main(
        _cli(
            tmp_path / "out",
            ("own", OWN, AMD64, FIXTURES / "fixable.json"),
            ("own", OWN, ARM64, _arm64_copy(tmp_path, FIXTURES / "no-fix.json")),
        )
    )
    written = [
        capsys.readouterr().out,
        summary.read_text(encoding="utf-8"),
        *(path.read_text(encoding="utf-8") for path in (tmp_path / "out").iterdir()),
    ]
    for text in written:
        assert "SEEDED-TITLE" not in text
        assert "SEEDED-DESCRIPTION" not in text


def _arm64_copy(tmp_path: Path, source: Path) -> Path:
    data = json.loads(source.read_text(encoding="utf-8"))
    data["Metadata"]["ImageConfig"]["architecture"] = "arm64"
    return _write(tmp_path, f"arm64-{source.name}", data)


def test_the_step_summary_counts_per_image_and_platform(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    status = sg.main(
        _cli(
            tmp_path / "out",
            ("own", OWN, AMD64, FIXTURES / "fixable.json"),
            ("own", OWN, ARM64, _arm64_copy(tmp_path, FIXTURES / "no-fix.json")),
        )
    )
    capsys.readouterr()
    assert status == 1
    text = summary.read_text(encoding="utf-8")
    assert text.startswith("earlier step\n")
    # image | platform | failing | excepted | without fix | medium | low | unknown
    assert f"| `{OWN}` | {AMD64} | 2 | 0 | 0 | 1 | 0 | 0 |" in text
    assert f"| `{OWN}` | {ARM64} | 0 | 0 | 2 | 0 | 1 | 0 |" in text
    assert "no-fix.txt" in text
    assert (tmp_path / "out" / "summary.md").read_text(encoding="utf-8") in text


def test_the_committed_fixtures_are_the_seeded_ones() -> None:
    fixable = json.loads((FIXTURES / "fixable.json").read_text(encoding="utf-8"))
    found = fixable["Results"][0]["Vulnerabilities"]
    gated = [f for f in found if f["Severity"] in ("CRITICAL", "HIGH")]
    assert {f["Severity"] for f in gated} == {"CRITICAL", "HIGH"}
    assert all(f.get("FixedVersion") for f in gated)
    no_fix = json.loads((FIXTURES / "no-fix.json").read_text(encoding="utf-8"))
    gated = [f for f in no_fix["Results"][0]["Vulnerabilities"] if f["Severity"] != "LOW"]
    assert {f["Severity"] for f in gated} == {"CRITICAL", "HIGH"}
    assert not any(f.get("FixedVersion") for f in gated)


# --- third-party entries ------------------------------------------------------------


@pytest.mark.parametrize("arch", ["amd64", "arm64"])
def test_a_14_day_entry_for_the_scanned_digest_waives_exactly_that_finding(
    tmp_path: Path, arch: str
) -> None:
    outcome = _gate([_db_report(tmp_path, arch)], [_entry("libzstd1")])
    assert outcome.problems == []
    assert [(f.package, f.id) for _, f, _ in outcome.excepted] == [("libzstd1", "CVE-2026-124851")]
    # The same id in the other package is not covered by that entry.
    assert [(f.package, f.id) for _, f in outcome.failing] == [("zstd", "CVE-2026-124851")]
    assert [(f.package, f.id) for _, f in outcome.no_fix] == [("libxml2", "CVE-2026-6653")]
    assert not outcome.passed
    both = _gate([_db_report(tmp_path, arch)], [_entry("libzstd1"), _entry("zstd")])
    assert both.passed
    assert both.problems == []
    assert len(both.excepted) == 2


def test_a_signed_entry_waives_as_well(tmp_path: Path) -> None:
    signed = "signed 2026-11-26"
    entries = [_entry(p, countersignature=signed) for p in ("libzstd1", "zstd")]
    assert _gate([_db_report(tmp_path)], entries, TODAY + datetime.timedelta(days=1)).passed


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"expires": datetime.date(2026, 12, 10)}, "14 days"),
        ({"image": "docker.io/library/postgres:18.7"}, "digest"),
        ({"image": f"docker.io/library/postgres:18.7@{OTHER}"}, "not pinned"),
        ({"image": f"docker.io/library/postgres@{OTHER}"}, "not pinned"),
        ({"countersignature": None}, "countersignature"),
        ({"countersignature": "approved"}, "countersignature"),
        ({"added": None}, "added"),
        ({"expires": datetime.date(2026, 11, 24)}, "after"),
        ({"package": "lib zstd"}, "package"),
        ({"purls": ["pkg:deb/debian/zstd"]}, "unknown"),
        ({"expired_at": datetime.date(2026, 12, 9)}, "unknown"),
    ],
)
def test_a_wider_or_unscoped_third_party_entry_is_refused_and_waives_nothing(
    tmp_path: Path, change: dict[str, Any], word: str
) -> None:
    outcome = _gate([_db_report(tmp_path)], [_entry("libzstd1", **change), _entry("zstd")])
    assert word in "\n".join(outcome.problems)
    assert not outcome.passed
    assert "libzstd1" in [f.package for _, f in outcome.failing]


def test_an_entry_without_a_tag_but_with_the_pinned_digest_waives(tmp_path: Path) -> None:
    image = f"docker.io/library/postgres@{DIGEST}"
    entries = [_entry(p, image=image) for p in ("libzstd1", "zstd")]
    assert _gate([_db_report(tmp_path)], entries).passed


def test_an_expired_entry_fails_the_run(tmp_path: Path) -> None:
    entries = [_entry(p) for p in ("libzstd1", "zstd")]
    assert _gate([_db_report(tmp_path)], entries, datetime.date(2026, 12, 9)).passed
    outcome = _gate([_db_report(tmp_path)], entries, datetime.date(2026, 12, 10))
    assert not outcome.passed
    assert "expired" in "\n".join(outcome.problems)
    assert len(outcome.failing) == 2


def test_an_entry_for_another_digest_waives_nothing(tmp_path: Path) -> None:
    # Pinned, so the entry is valid, but the scanned image is another digest.
    other = f"docker.io/library/postgres:18.7@{OTHER}"
    outcome = sg.run(
        [_db_report(tmp_path)],
        {"vulnerabilities": [_entry(p, image=other) for p in ("libzstd1", "zstd")]},
        today=TODAY,
        pinned=[DB, other],
        own=["ghcr.io/fidonis/papaia-assist"],
        platforms=(AMD64, ARM64),
    )
    assert outcome.excepted == []
    assert len(outcome.failing) == 2


def test_a_third_party_entry_never_waives_the_own_image(tmp_path: Path) -> None:
    data = _report(OWN, "amd64", _finding("CVE-2026-124851", "libzstd1", "HIGH", ZSTD_FIXED))
    scan = sg.Scan("own", OWN, AMD64, _write(tmp_path, "own.json", data))
    outcome = _gate([scan], [_entry("libzstd1", image=DB)])
    assert len(outcome.failing) == 1


def test_an_entry_that_covers_only_findings_without_a_fix_fails(tmp_path: Path) -> None:
    entry = _entry("libxml2", id="CVE-2026-6653")
    outcome = _gate([_db_report(tmp_path)], [_entry("libzstd1"), _entry("zstd"), entry])
    assert not outcome.passed
    assert "only findings without a fix" in "\n".join(outcome.problems)


# --- entries for the own image (rules unchanged, never for a third-party image) -----


def test_an_own_image_entry_holds_for_the_own_image_only(tmp_path: Path) -> None:
    own_entry = {
        "id": "CVE-2026-124851",
        "purls": ["pkg:deb/debian/libzstd1"],
        "statement": "own image: fixed package installed by the next build",
        "expired_at": datetime.date(2027, 1, 31),
    }
    data = _report(OWN, "amd64", _finding("CVE-2026-124851", "libzstd1", "HIGH", ZSTD_FIXED))
    own = sg.Scan("own", OWN, AMD64, _write(tmp_path, "own.json", data))
    outcome = _gate([own, _db_report(tmp_path)], [own_entry])
    assert [(s.kind, f.package) for s, f, _ in outcome.excepted] == [("own", "libzstd1")]
    assert sorted(f.package for _, f in outcome.failing) == ["libzstd1", "zstd"]
    by_path = {k: v for k, v in own_entry.items() if k != "purls"} | {"paths": ["usr/lib/x"]}
    gosu = _finding("CVE-2026-124851", "stdlib", "HIGH", "1.25.9")
    gosu["PkgPath"] = "usr/lib/x"
    path_scan = sg.Scan("own", OWN, AMD64, _write(tmp_path, "p.json", _report(OWN, "amd64", gosu)))
    assert _gate([path_scan], [by_path]).passed


def test_an_expired_own_image_entry_stops_waiving(tmp_path: Path) -> None:
    own_entry = {
        "id": "CVE-2026-990002",
        "purls": ["pkg:deb/debian/libseeded-high1"],
        "statement": "own image: fixed package installed by the next build",
        "expired_at": datetime.date(2026, 11, 24),
    }
    scan = sg.Scan("own", OWN, AMD64, FIXTURES / "fixable.json")
    outcome = _gate([scan], [own_entry])
    assert {f.id for _, f in outcome.failing} == {"CVE-2026-990001", "CVE-2026-990002"}


# --- input at the boundary ----------------------------------------------------------


def _broken(change: Any) -> dict[str, Any]:
    data = json.loads((FIXTURES / "fixable.json").read_text(encoding="utf-8"))
    change(data)
    return data  # type: ignore[no-any-return]


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(SchemaVersion=1),
        lambda d: d.update(Results=[]),
        lambda d: d.pop("Results"),
        lambda d: d["Results"][0]["Vulnerabilities"][0].update(Severity="SEVERE"),
        lambda d: d["Results"][0]["Vulnerabilities"][0].update(VulnerabilityID="x y"),
        lambda d: d["Results"][0]["Vulnerabilities"][0].update(PkgName=""),
        lambda d: d["Results"][0]["Vulnerabilities"][0].update(FixedVersion=3),
        lambda d: d["Results"][0]["Vulnerabilities"][0].update(FixedVersion="1.0 2.0"),
        lambda d: d["Results"][0]["Vulnerabilities"][0].update(FixedVersion="1.0,, 2.0"),
        lambda d: d["Results"][0]["Vulnerabilities"][0].update(FixedVersion=", 2.0"),
        lambda d: d["Results"][0].update(Vulnerabilities={"a": 1}),
        lambda d: d["Metadata"]["ImageConfig"].update(architecture="arm64"),
    ],
)
def test_a_report_of_another_shape_stops_the_gate(tmp_path: Path, change: Any) -> None:
    report = _write(tmp_path, "r.json", _broken(change))
    with pytest.raises(sg.GateError):
        sg.read_report(sg.Scan("own", OWN, AMD64, report))


def test_a_report_that_is_not_json_stops_the_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "r.json"
    report.write_text("{", encoding="utf-8")
    assert sg.main(_cli(tmp_path / "out", ("own", OWN, AMD64, report))) == 2
    assert "r.json" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("scan", "word"),
    [
        (("third", OWN, AMD64), "kind"),
        (("own", OWN, "linux/s390x"), "platform"),
        (("own", "ghcr.io/fidonis/other:0.1.0@sha256:" + "0" * 64, AMD64), "own image"),
        (("foreign", f"docker.io/library/postgres:18.6@{DIGEST}", AMD64), "not pinned"),
        (("foreign", "docker.io/library/postgres:18.7", AMD64), "digest"),
    ],
)
def test_a_scan_that_names_no_known_image_stops_the_gate(
    tmp_path: Path, scan: tuple[str, str, str], word: str
) -> None:
    with pytest.raises(sg.GateError, match=word):
        _gate([sg.Scan(*scan, FIXTURES / "no-fix.json")], [])


def test_a_foreign_report_must_name_the_scanned_reference(tmp_path: Path) -> None:
    data = _report(f"docker.io/library/postgres:18.7@{OTHER}", "amd64")
    data["Results"][0]["Vulnerabilities"] = None
    scan = sg.Scan("foreign", DB, AMD64, _write(tmp_path, "db.json", data))
    with pytest.raises(sg.GateError, match="names"):
        sg.read_report(scan)


def test_a_finding_listed_twice_in_one_report_counts_once(tmp_path: Path) -> None:
    data = _broken(lambda d: d["Results"].append(copy.deepcopy(d["Results"][0])))
    scan = sg.Scan("own", OWN, AMD64, _write(tmp_path, "r.json", data))
    assert len(_gate([scan], []).failing) == 2


def test_the_cli_without_a_scan_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        sg.main(["--out", "x"])
    capsys.readouterr()


def test_the_cli_reads_the_pinned_images_of_the_delivery(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = ri.foreign_refs(ROOT, ri.load_config(ROOT))
    db = next(ref for ref in pinned if "/postgres:" in ref)
    data = _report(db, "arm64", _finding("CVE-2026-990010", "libseeded", "HIGH", None))
    report = _write(tmp_path, "db.json", data)
    assert sg.main(_cli(tmp_path / "out", ("foreign", db, ARM64, report))) == 0
    assert f"{db} {ARM64} CVE-2026-990010" in capsys.readouterr().out


# --- the pinned database image and its entries --------------------------------------

# The PostgreSQL image the delivery pins (same constant as in test_release_images.py).
PINNED_POSTGRES = (
    "docker.io/library/postgres:18.7"
    "@sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328"
)


def _committed() -> Any:
    return yaml.safe_load((ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8"))


def _entry_day() -> datetime.date:
    """The day the committed entries hold from: the later of the day they were added and
    the day they were countersigned (a signature may not lie in the future)."""
    days: list[datetime.date] = []
    for entry in _committed()["vulnerabilities"]:
        if entry.get("image") != PINNED_POSTGRES:
            continue
        days.append(entry["added"])
        signature = str(entry.get("countersignature", ""))
        if signature.startswith("signed "):
            days.append(datetime.date.fromisoformat(signature.removeprefix("signed ")))
    return max(days)


def _pinned_report(tmp_path: Path, arch: str, *extra: dict[str, Any]) -> sg.Scan:
    """The fixable findings the scan of the pinned digest reports, plus ``extra``."""
    findings = [
        _finding(entry["id"], entry["package"], "HIGH", "fixed")
        for entry in _committed()["vulnerabilities"]
        if entry.get("image") == PINNED_POSTGRES
    ]
    data = _report(PINNED_POSTGRES, arch, *findings, *extra)
    path = _write(tmp_path, f"pinned.{arch}.json", data)
    return sg.Scan("foreign", PINNED_POSTGRES, f"linux/{arch}", path)


def test_the_committed_entries_waive_the_fixable_findings_of_the_pinned_digest(
    tmp_path: Path,
) -> None:
    pinned = ri.foreign_refs(ROOT, ri.load_config(ROOT))
    assert PINNED_POSTGRES in pinned
    scans = [_pinned_report(tmp_path, arch) for arch in ("amd64", "arm64")]
    outcome = sg.run(
        scans,
        _committed(),
        today=_entry_day(),
        pinned=pinned,
        own=["ghcr.io/fidonis/papaia-assist"],
        platforms=(AMD64, ARM64),
    )
    assert outcome.problems == []
    assert outcome.failing == []
    assert outcome.passed
    # A fixable finding outside the entries still fails the gate.
    extra = _finding("CVE-2026-990020", "libssl3t64", "HIGH", "3.5.9-1~deb13u2")
    outcome = sg.run(
        [_pinned_report(tmp_path, "amd64", extra)],
        _committed(),
        today=_entry_day(),
        pinned=pinned,
        own=["ghcr.io/fidonis/papaia-assist"],
        platforms=(AMD64, ARM64),
    )
    assert [(f.package, f.id) for _, f in outcome.failing] == [("libssl3t64", "CVE-2026-990020")]


def test_the_milestone_gate_accepts_a_pending_entry(tmp_path: Path) -> None:
    entries = [_entry(p, countersignature="pending") for p in ("libzstd1", "zstd")]
    assert _gate([_db_report(tmp_path)], entries).passed


def test_a_fix_in_several_release_lines_is_one_fixable_finding(tmp_path: Path) -> None:
    # Go findings name the first fixed release of each line, comma separated.
    lines = "1.24.13, 1.25.7, 1.26.0-rc.3"
    finding = _finding("CVE-2025-68121", "stdlib", "CRITICAL", lines)
    finding["PkgIdentifier"] = {"PURL": "pkg:golang/stdlib@v1.24.6"}
    data = _report(DB, "amd64", finding)
    scan = sg.Scan("foreign", DB, AMD64, _write(tmp_path, "gosu.json", data))
    [read] = sg.read_report(scan)
    assert read.fixed == lines
    outcome = _gate([scan], [])
    assert [(f.package, f.id) for _, f in outcome.failing] == [("stdlib", "CVE-2025-68121")]
    waived = _gate([scan], [_entry("stdlib", id="CVE-2025-68121")])
    assert waived.passed
