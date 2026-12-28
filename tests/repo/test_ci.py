"""The required CI jobs and their pinning (OP-10, OS-06).

The pipeline is green only with lint, tests, the license check against the
platform policy, the secret scan over the full history, the vulnerability
scan, the static conformance suite of the kit, the word check and the commit
and title checks. Tests that need the development stack are not part of it; the
database tests start their own PostgreSQL.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import check_commits
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github" / "workflows" / "ci.yml"
LIVE = ROOT / ".github" / "workflows" / "live.yml"
KIT_VERSION = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))["version"]
KIT_WHEEL = (
    ROOT / "vendor" / "papaia-kit" / KIT_VERSION / f"papaia_kit-{KIT_VERSION}-py3-none-any.whl"
)

REQUIRED_JOBS = {
    "lint",
    "test",
    "database",
    "licenses",
    "static",
    "secrets",
    "vulnerabilities",
    "commits",
    "shellcheck",
    "hadolint",
}
LIVE_TARGETS = ("dev-up", "dev-smoke", "test-live", "test-model", "dev-channels")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}\b")
ACTION_SHA = re.compile(r"^[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}$")


def _workflow(path: Path) -> dict[Any, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _run_lines(job: dict[str, Any]) -> str:
    return "\n".join(str(step.get("run", "")) for step in job.get("steps", []))


def _make_recipe(target: str) -> str:
    lines = (ROOT / "Makefile").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{target}:"))
    body = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        body.append(line)
    return "\n".join(body)


@pytest.mark.req("OP-10")
def test_ci_has_every_required_job() -> None:
    # ASS-40-A1: lint, types, tests, collections, Dockerfile and shell checks are
    # required jobs; the image build is the workflow images.yml.
    jobs = _workflow(CI)["jobs"]
    assert set(jobs) >= REQUIRED_JOBS
    for name in REQUIRED_JOBS:
        assert jobs[name].get("if") in (None, "github.event_name == 'pull_request'"), name
        assert jobs[name].get("timeout-minutes"), name


@pytest.mark.req("OP-10")
def test_required_jobs_need_no_running_stack() -> None:
    # ASS-40-A4: no required test ends for want of an environment.
    text = CI.read_text(encoding="utf-8")
    for target in LIVE_TARGETS:
        assert f"make {target}" not in text, target
    jobs = _workflow(CI)["jobs"]
    assert "dev-smoke" not in jobs


@pytest.mark.req("OP-10")
def test_the_branch_rules_require_every_job_a_pull_request_runs() -> None:
    # ASS-40-A2: `main` and the release branches merge only with green required
    # jobs; the rule names exactly the jobs a pull request and the queue run.
    rules = yaml.safe_load((ROOT / ".github" / "branch-rules.yml").read_text(encoding="utf-8"))
    assert set(rules) == {"branches", "merge", "required_checks"}
    assert rules["branches"] == ["main", "releases/**"] and rules["merge"] == "squash"
    required = rules["required_checks"]
    assert len(required) == len(set(required))
    on_change = set()
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        flow = _workflow(path)
        triggers = flow.get("on") or flow.get(True)
        assert isinstance(triggers, dict)
        if "pull_request" not in triggers:
            continue
        assert "merge_group" in triggers, path.name
        for job in flow["jobs"].values():
            cond = str(job.get("if", ""))
            if "workflow_dispatch" in cond or "refs/tags/" in cond:
                continue
            if cond.startswith("github.event_name == 'schedule' &&"):
                continue
            on_change.add(job["name"])
    assert set(required) == on_change


@pytest.mark.req("OP-10")
def test_live_tests_run_as_their_own_named_workflow() -> None:
    # ASS-40-A4: the tests against real neighbours are their own, named job that
    # starts the services it needs itself.
    live = _workflow(LIVE)
    # YAML 1.1 reads the key `on` as the boolean true.
    triggers = live.get("on") or live.get(True)
    assert isinstance(triggers, dict)
    # The full stack starts by hand; the round trip job runs on every change
    # of a release branch (tests/repo/test_ci_runner_guard.py).
    assert "workflow_dispatch" in triggers
    job = live["jobs"]["live"]
    assert job["if"] == "github.event_name == 'workflow_dispatch'"
    assert job["name"]
    run = _run_lines(job)
    assert "make dev-up" in run
    assert "make test-live" in run
    assert "make dev-reset" in run


@pytest.mark.req("OP-10")
def test_the_database_job_runs_every_live_test_that_needs_no_more_than_the_database() -> None:
    # A new live test runs here unless it says that it needs more (mark `stack`),
    # so export and erasure cannot drift unnoticed.
    run = _run_lines(_workflow(CI)["jobs"]["database"])
    assert run.index("make dev-db") < run.index("make test-db")
    assert 'pytest -m "live and not stack and not model"' in _make_recipe("test-db")
    start = _make_recipe("dev-db")
    assert "up -d --wait assist-db\n" in start
    assert "app.services.main assist-migrate" in start


@pytest.mark.req("OP-10")
def test_each_job_calls_the_make_target_that_runs_locally() -> None:
    jobs = _workflow(CI)["jobs"]
    expected = {
        "lint": "make lint",
        "test": "make test",
        "database": "make test-db",
        "licenses": "make check-license-policy",
        "static": "make check-static",
        "secrets": "make secrets",
        "vulnerabilities": "make vulns",
        "shellcheck": "make lint-shell",
        "hadolint": "make lint-docker",
    }
    for job, command in expected.items():
        assert command in _run_lines(jobs[job]), job


@pytest.mark.req("OP-10")
def test_the_tests_job_proves_every_must_criterion_with_its_report() -> None:
    # ASS-40-A1: the job "Tests" writes its JUnit report and hands the same file
    # to the check of the MUSS criteria; `make lint` checks the citations.
    run = _run_lines(_workflow(CI)["jobs"]["test"])
    tests = re.search(r"make test JUNIT=(\S+)", run)
    check = re.search(r"make check-must-run JUNIT=(\S+)", run)
    assert tests and check and tests.group(1) == check.group(1)
    assert run.index("make test") < run.index("make check-must-run")
    lint = (ROOT / "Makefile").read_text(encoding="utf-8").split("\nlint:", 1)[1].split("##")[0]
    assert "check-must" in lint.split()
    assert "--junitxml" in _make_recipe("test")


@pytest.mark.req("OP-10")
def test_skipped_tests_are_reported_with_their_count_and_reason() -> None:
    # ASS-40-A4: no test is skipped silently; the summary names every skip.
    opts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"][
        "ini_options"
    ]["addopts"]
    assert "-ra" in opts and "--strict-markers" in opts


@pytest.mark.req("OP-10")
def test_secret_scan_sees_the_whole_history() -> None:
    job = _workflow(CI)["jobs"]["secrets"]
    checkout = next(
        s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout")
    )
    assert checkout["with"]["fetch-depth"] == 0
    recipe = _make_recipe("secrets")
    assert "scripts/check-secrets.sh" in recipe


@pytest.mark.req("OP-10")
def test_every_ignored_secret_finding_is_explained() -> None:
    lines = (ROOT / ".gitleaksignore").read_text(encoding="utf-8").splitlines()
    entries = [line for line in lines if line and not line.startswith("#")]
    assert entries
    # file:rule:line, valid in every commit; a commit hash cannot appear in the
    # commit that first adds the file.
    fingerprint = re.compile(r"^[\w./-]+:[a-z0-9-]+:\d+$")
    for number, line in enumerate(lines):
        if line and not line.startswith("#"):
            assert fingerprint.match(line), line
            assert lines[number - 1].startswith("#"), f"no reason above {line}"


@pytest.mark.req("OP-10")
def test_actions_are_pinned_by_commit() -> None:
    for path in (CI, LIVE):
        for job in _workflow(path)["jobs"].values():
            for step in job.get("steps", []):
                if "uses" in step:
                    assert ACTION_SHA.match(step["uses"]), step["uses"]


@pytest.mark.req("OP-10")
def test_tool_images_are_pinned_by_digest() -> None:
    sources = [CI, LIVE, ROOT / "Makefile", *sorted((ROOT / "scripts").glob("*.sh"))]
    image = re.compile(r"(?:docker\.io|ghcr\.io|quay\.io)/[\w./-]+:[\w.-]+(?:@sha256:[0-9a-f]+)?")
    found = 0
    for path in sources:
        for match in image.finditer(path.read_text(encoding="utf-8")):
            found += 1
            assert DIGEST.search(match.group(0)), f"{path.name}: {match.group(0)}"
    assert found >= 4
    hadolint = _run_lines(_workflow(CI)["jobs"]["hadolint"])
    assert "hadolint/hadolint:" not in hadolint, "the job uses the pinned image of the Makefile"


@pytest.mark.req("OP-10")
def test_kit_wheel_matches_its_lock_entries() -> None:
    digest = hashlib.sha256(KIT_WHEEL.read_bytes()).hexdigest()
    kit_lock = tomllib.loads((ROOT / "kit.lock").read_text(encoding="utf-8"))
    assert kit_lock["version"] == KIT_VERSION
    assert re.fullmatch(r"[0-9a-f]{40}", kit_lock["commit"])
    assert kit_lock["files"] == [
        {"path": str(KIT_WHEEL.relative_to(ROOT)), "sha256": digest},
    ]
    assert f"sha256:{digest}" in (ROOT / "uv.lock").read_text(encoding="utf-8")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    # The frame of every page is the kit's: a dependency at run time (ADR 0045).
    assert f"papaia-kit=={KIT_VERSION}" in project["project"]["dependencies"]
    assert not any(d.startswith("papaia-kit") for d in project["dependency-groups"]["dev"])
    assert project["tool"]["uv"]["sources"]["papaia-kit"] == {
        "path": str(KIT_WHEEL.relative_to(ROOT))
    }


@pytest.mark.req("OP-10")
def test_static_suite_of_the_kit_passes_over_the_server_code() -> None:
    assert "papaia-kit conformance static src" in _make_recipe("check-static")
    kit = shutil.which("papaia-kit")
    assert kit, "papaia-kit is not installed (uv sync --locked)"
    r = subprocess.run(
        [kit, "conformance", "static", "src"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


@pytest.mark.req("OP-10")
def test_static_exceptions_are_temporary_and_explained() -> None:
    data = tomllib.loads((ROOT / "static-exceptions.toml").read_text(encoding="utf-8"))
    assert data["version"] == 1
    for entry in data.get("exception", []):
        assert entry["input"] in {"fixed", "operator-config"}
        assert len(entry["reason"]) >= 40
        assert "security officer" in entry["approved_by"]


@pytest.mark.req("OS-06")
def test_license_check_follows_the_platform_policy() -> None:
    recipe = _make_recipe("check-license-policy")
    assert "papaia-kit licenses check --python-project ." in recipe
    data = tomllib.loads((ROOT / "license-exceptions.toml").read_text(encoding="utf-8"))
    adrs = {p.name[:4] for p in (ROOT / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md")}
    for entry in data.get("exception", []):
        assert entry["adr"] in adrs, entry["package"]
        assert entry["scope"] in {"runtime", "build", "test", "service"}
    for entry in data.get("verified", []):
        assert entry["source"].startswith("https://"), entry["package"]


@pytest.mark.req("OP-10")
def test_vulnerability_scan_reads_the_lock_file() -> None:
    recipe = _make_recipe("vulns")
    assert "uv.lock" in recipe
    # The runtime lock the image installs from (with hashes).
    assert "docker/assist/requirements.txt" in recipe
    assert DIGEST.search(recipe) or "OSV_SCANNER_IMAGE" in recipe


@pytest.mark.req("OP-10")
def test_what_the_assistant_hands_to_the_public_repositories_passes_their_rules() -> None:
    # ASS-39-A6: the add-on bundle the core installs and the patches for the core,
    # Flow and the knowledge map are UTF-8 text with LF line ends and name no
    # absolute path of a machine and no private key.
    files = subprocess.run(
        ["git", "ls-files", "deploy/papaia-addon", "docs/upstream"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert any(f.startswith("deploy/") for f in files)
    assert any(f.startswith("docs/upstream/") for f in files)
    machine_path = re.compile(r"(?:/Users/|/home/)[A-Za-z0-9._-]+/|[A-Za-z]:\\Users\\")
    key_block = re.compile("-----BEGIN [A-Z ]*" + "PRIVATE KEY-----")
    for name in files:
        data = (ROOT / name).read_bytes()
        assert b"\r\n" not in data, name
        body = data.decode("utf-8")
        assert not machine_path.search(body), name
        assert not key_block.search(body), name


@pytest.mark.req("OP-10")
def test_pr_title_check_follows_conventional_commits() -> None:
    assert check_commits.main(["--title", "ci: make ci green with license checks"]) == 0
    assert check_commits.main(["--title", "Make CI green."]) == 1
    assert check_commits.main(["--title", "ci: make ci green."]) == 1
    job = _workflow(CI)["jobs"]["commits"]
    run = _run_lines(job)
    assert "--title" in run
    assert "${{ github.event.pull_request.title }}" not in run, "title only through env"
    env = {k: v for step in job["steps"] for k, v in step.get("env", {}).items()}
    assert env.get("TITLE") == "${{ github.event.pull_request.title }}"


@pytest.mark.req("OP-10")
def test_kit_word_and_static_tools_run_from_the_locked_environment() -> None:
    for target in ("check-static", "check-license-policy"):
        assert "$(UV_RUN) papaia-kit" in _make_recipe(target), target


# --- Secret scan guard on real repositories (gitleaks container) -------------

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.org",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.org",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _git(repo: Path, *args: str) -> str:
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", **_GIT_ENV}
    r = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=True
    )
    return r.stdout


def _commit_file(repo: Path, name: str, text: str, message: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)


def _scan_repo(tmp_path: Path) -> Path:
    """A repository with the scan script, an empty ignore file, a merge commit
    without a patch and an empty commit, the shapes a pull request checkout has."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    shutil.copy2(ROOT / "scripts" / "check-secrets.sh", repo / "scripts" / "check-secrets.sh")
    (repo / ".gitleaksignore").write_text("# no known values\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "chore: add scan")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "chore: empty")
    _git(repo, "checkout", "-q", "-b", "side")
    _commit_file(repo, "side.txt", "side\n", "feat: side")
    _git(repo, "checkout", "-q", "main")
    _commit_file(repo, "main.txt", "main\n", "feat: main")
    _git(repo, "merge", "-q", "--no-ff", "side", "-m", "merge side")
    _git(repo, "mv", "main.txt", "renamed.txt")
    _git(repo, "commit", "-q", "-m", "refactor: rename only")
    return repo


def _run_scan(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(repo / "scripts" / "check-secrets.sh")],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


@pytest.mark.docker
@pytest.mark.req("OP-10")
def test_secret_scan_passes_on_history_with_merge_and_empty_commits(tmp_path: Path) -> None:
    repo = _scan_repo(tmp_path)
    assert int(_git(repo, "rev-list", "--count", "HEAD")) == 6
    r = _run_scan(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no leaks" in r.stdout


@pytest.mark.docker
@pytest.mark.req("OP-10")
def test_secret_scan_fails_on_a_shallow_clone(tmp_path: Path) -> None:
    repo = _scan_repo(tmp_path)
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow))
    assert _git(shallow, "rev-parse", "--is-shallow-repository").strip() == "true"
    r = _run_scan(shallow)
    assert r.returncode == 1
    assert "shallow" in r.stderr


@pytest.mark.docker
@pytest.mark.req("OP-10")
def test_secret_scan_fails_on_a_planted_key_even_when_removed_later(tmp_path: Path) -> None:
    repo = _scan_repo(tmp_path)
    # Synthetic token, built at run time so no literal reaches a tracked file.
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    body = "".join(alphabet[b % len(alphabet)] for b in hashlib.sha256(b"planted").digest())
    token = "ghp" + "_" + (body + body)[:36]
    _commit_file(repo, "config.txt", f"token = {token}\n", "feat: config")
    _git(repo, "rm", "-q", "config.txt")
    _git(repo, "commit", "-q", "-m", "fix: remove config")
    r = _run_scan(repo)
    assert r.returncode == 1, r.stdout
    assert "leaks found" in r.stderr
    assert token not in r.stdout + r.stderr, "findings are redacted"


def _planted_token() -> str:
    # Synthetic token, built at run time so no literal reaches a tracked file.
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    body = "".join(alphabet[b % len(alphabet)] for b in hashlib.sha256(b"lock").digest())
    return "ghp" + "_" + (body + body)[:36]


def _lock_repo(tmp_path: Path) -> Path:
    """A repository whose lockfile is marked `-diff` in .gitattributes, as in
    this repo, and whose last commit changes only that lockfile."""
    repo = _scan_repo(tmp_path)
    attributes = "uv.lock linguist-generated=true -diff\n"
    (repo / ".gitattributes").write_text(attributes, encoding="utf-8")
    _commit_file(repo, "uv.lock", "version = 1\n", "build: add lock")
    _commit_file(repo, "uv.lock", "version = 1\nrevision = 2\n", "build(deps): bump lock")
    return repo


@pytest.mark.docker
@pytest.mark.req("OP-10")
def test_secret_scan_passes_on_a_commit_that_changes_only_a_diff_suppressed_lock(
    tmp_path: Path,
) -> None:
    repo = _lock_repo(tmp_path)
    r = _run_scan(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no leaks" in r.stdout


@pytest.mark.docker
@pytest.mark.req("OP-10")
def test_secret_scan_finds_a_key_in_a_diff_suppressed_lock(tmp_path: Path) -> None:
    repo = _lock_repo(tmp_path)
    token = _planted_token()
    _commit_file(repo, "uv.lock", f"version = 1\ntoken = {token}\n", "build(deps): bump lock")
    r = _run_scan(repo)
    assert r.returncode == 1, r.stdout
    assert "leaks found" in r.stderr
    assert token not in r.stdout + r.stderr, "findings are redacted"


@pytest.mark.docker
@pytest.mark.req("OP-10")
def test_secret_scan_fails_when_the_scanner_reads_fewer_commits(tmp_path: Path) -> None:
    repo = _scan_repo(tmp_path)
    real = shutil.which("docker")
    assert real is not None
    # A docker in front of the real one: the scanner run reports one commit,
    # as after a wrong mount; every other call goes to the real docker.
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "docker").write_text(
        "#!/usr/bin/env bash\n"
        'for a in "$@"; do\n'
        '  if [[ $a == --log-opts=* ]]; then echo "INF 1 commits scanned."; exit 0; fi\n'
        "done\n"
        f'exec {real} "$@"\n',
        encoding="utf-8",
    )
    (shim / "docker").chmod(0o755)
    r = subprocess.run(
        [str(repo / "scripts" / "check-secrets.sh")],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
        env={**os.environ, "PATH": f"{shim}:{os.environ['PATH']}"},
    )
    assert r.returncode == 1, r.stdout + r.stderr
    assert re.search(r"scanned 1 of [2-9]\d* commits", r.stderr), r.stderr
