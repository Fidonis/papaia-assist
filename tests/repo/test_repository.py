"""Repository rules that hold from the first commit (OS-03, OS-05, OS-06, OS-10, NF-12)."""

from __future__ import annotations

import base64
import re
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath

import check_examples
import check_foreign_marks
import pytest
import traceability
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.req("NF-12")
def test_register_holds_the_counts_of_the_specification() -> None:
    reg = traceability.load_register()
    prefixes = [r["id"].split("-")[0] for r in reg]
    assert {p: prefixes.count(p) for p in traceability.EXPECTED} == traceability.EXPECTED
    assert len(reg) == 153
    assert len({r["id"] for r in reg}) == 153
    assert all(r["ms"] in traceability.MILESTONES for r in reg)
    assert all(r["status"] in traceability.STATUS_DE for r in reg)


@pytest.mark.req("NF-12")
def test_marker_collection_finds_this_file() -> None:
    markers = traceability.collect_markers(ROOT / "tests")
    assert any("test_repository.py" in t for t in markers["NF-12"])


@pytest.mark.req("OS-05")
def test_license_is_mit_with_fidonis_copyright() -> None:
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("MIT License")
    assert "Fidonis GmbH" in text
    assert "Developer Certificate of Origin" in (ROOT / "CONTRIBUTING.md").read_text()


@pytest.mark.req("OS-03")
def test_foreign_marks_check_passes() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_foreign_marks.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.req("OS-03")
def test_foreign_marks_check_catches_a_planted_name() -> None:
    name = base64.b64decode("YW1haWtv").decode()
    findings = check_foreign_marks.check_text(PurePosixPath("x.md"), f"works like {name}")
    assert findings


@pytest.mark.req("OS-06")
def test_every_runtime_dependency_is_listed() -> None:
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    listed = (ROOT / "THIRD_PARTY_LICENSES.md").read_text().lower()
    for dep in deps:
        name = re.split(r"[<>=\[ ]", dep, maxsplit=1)[0].lower()
        assert name in listed, f"{name} missing in THIRD_PARTY_LICENSES.md"


@pytest.mark.req("OS-10")
def test_readme_sections_follow_the_manager_in_order() -> None:
    headings = [
        line[3:].strip()
        for line in (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("## ")
    ]
    expected = [
        "Architecture",
        "Quick start (Docker)",
        "How it works",
        "REST API",
        "Layout",
        "Setup",
        "About Fidonis",
        "License",
    ]
    positions = [headings.index(h) for h in expected]
    assert positions == sorted(positions)


@pytest.mark.req("OS-01")
def test_engineering_reference_states_the_clean_room_rules() -> None:
    text = (ROOT / "docs" / "engineering.md").read_text(encoding="utf-8")
    for phrase in ("No access to the source material", "Nothing is copied", "not named"):
        assert phrase in text


@pytest.mark.req("OS-09")
def test_cra_technical_file_exists() -> None:
    assert (ROOT / "docs" / "cra" / "README.md").is_file()


@pytest.mark.req("OP-09")
def test_development_stack_has_every_stand_in() -> None:
    compose = yaml.safe_load((ROOT / "docker/dev/docker-compose.yml").read_text())
    services = compose["services"]
    assert {"assist-db", "keycloak", "litellm", "ollama", "mail"} <= set(services)
    channels = yaml.safe_load((ROOT / "spikes/s4-channels/docker-compose.yml").read_text())
    assert len(channels["services"]) >= 3
    make = (ROOT / "Makefile").read_text()
    for target in ("dev-up:", "dev-smoke:", "dev-reset:", "dev-channels:"):
        assert f"\n{target}" in make
    assert (ROOT / "tests/live/test_smoke.py").is_file()


@pytest.mark.req("OP-09")
def test_identity_service_version_follows_the_core() -> None:
    image = yaml.safe_load((ROOT / "docker/dev/docker-compose.yml").read_text())["services"][
        "keycloak"
    ]["image"]
    assert image == "quay.io/keycloak/keycloak:26.7.0"  # papaia src/infra/keycloak at 717dc5b


@pytest.mark.req("OP-10")
def test_ci_runs_the_checks_of_the_sister_repositories() -> None:
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    jobs = ci["jobs"]
    assert {"lint", "test", "commits", "shellcheck", "hadolint"} <= set(jobs)
    make = (ROOT / "Makefile").read_text()
    lint_line = next(line for line in make.splitlines() if line.startswith("lint:"))
    for check in (
        "check-foreign-marks",
        "check-examples",
        "check-licenses",
        "lint-py",
        "lint-yaml",
        "lint-shell",
        "lint-docker",
    ):
        assert check in lint_line


@pytest.mark.req("OS-02")
def test_foreign_material_check_is_part_of_lint() -> None:
    make = (ROOT / "Makefile").read_text()
    assert "check-foreign-marks" in next(
        line for line in make.splitlines() if line.startswith("lint:")
    )
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_foreign_marks.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout


@pytest.mark.req("OS-04")
def test_example_data_is_synthetic() -> None:
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_examples.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout


@pytest.mark.req("OS-04")
def test_example_check_catches_a_real_address() -> None:
    problems = check_examples.problems
    assert problems("mail an jemand@fidonis.de") != []
    assert problems("mail an anna@example.test, DE00 1234 5678 9012 3456 78") == []
