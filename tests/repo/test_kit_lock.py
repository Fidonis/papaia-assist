"""The vendored kit 0.6.0: wheel, npm package and every pin name the same version and digest."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tarfile
import tomllib
import zipfile
from importlib import metadata
from pathlib import Path
from typing import Any

import papaia_kit
import pytest
import yaml
from papaia_kit import contract_dir

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.6.0"
# The kit release the repository vendors (MIT): the files of the release v0.6.0
# (version, commit, SOURCE_DATE_EPOCH and the SHA-256 of its SHA256SUMS). The
# version number alone does not tell a build from another, so the commit and the
# digests are pinned here and the vendored files must match them.
COMMIT = "a4323c74623e9545e0b014f4bb838183bb75cb4e"
SOURCE_DATE_EPOCH = 1798395509
WHEEL = f"vendor/papaia-kit/{VERSION}/papaia_kit-{VERSION}-py3-none-any.whl"
TARBALL = f"vendor/papaia-kit/js/papaia-kit-{VERSION}.tgz"
RELEASE_SHA256 = {
    WHEEL: "183be0ffb13ba4c50b887849581d8ade1d00d1068fd4df0b9d6cce7688bf282b",
    TARBALL: "1bfccdf85206eee56368dba2475e4a649e94142bec5ab40403c92641a1f54d1e",
}
# Kit files the repository copies from the kit source at COMMIT (kit-testing.lock).
TESTING = "vendor/papaia-kit/testing"
TESTING_SHA256 = {
    f"{TESTING}/issuer.py": "40f59106d22bcd61efa6ffc4c34acf56d5f2413a07b2e69d86a7598c28cab78a",
    f"{TESTING}/LICENSE": "2fa7ab966f460486dca3c398eea9aa744a41bc72e19642c7ce61d0bba9f54d69",
}


def _toml(name: str) -> dict[str, Any]:
    return tomllib.loads((ROOT / name).read_text(encoding="utf-8"))


def _sha(path: str) -> str:
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


@pytest.mark.req("OP-10")
def test_the_vendored_files_are_the_release_build_of_the_final_kit() -> None:
    """Every vendored kit file equals the release build record, byte for byte."""
    for path, digest in {**RELEASE_SHA256, **TESTING_SHA256}.items():
        assert _sha(path) == digest, path


@pytest.mark.req("OP-10")
def test_every_kit_lock_names_the_commit_of_the_final_kit() -> None:
    lock = _toml("kit.lock")
    assert (lock["version"], lock["commit"]) == (VERSION, COMMIT)
    assert lock["files"] == [{"path": WHEEL, "sha256": RELEASE_SHA256[WHEEL]}]
    js = _toml("vendor/papaia-kit/js/kit-js.lock")
    assert (js["version"], js["commit"]) == (VERSION, COMMIT)
    assert js["files"] == [{"path": TARBALL, "sha256": RELEASE_SHA256[TARBALL]}]
    testing = _toml("vendor/papaia-kit/testing/kit-testing.lock")
    assert (testing["version"], testing["commit"]) == (VERSION, COMMIT)
    assert {f["path"]: f["sha256"] for f in testing["files"]} == TESTING_SHA256


@pytest.mark.req("OP-10")
def test_no_file_names_a_superseded_kit_build() -> None:
    """Only CHANGELOG.md may keep history lines of kit builds that are not the final 0.1.0."""
    # The superseded 0.1.0 commits and the folded local cuts are assembled, so this
    # file does not name them itself.
    old = ["0ce4" + "127", "849e" + "344"]
    for cut in (f"0.1.{n}" for n in (1, 2)):
        old += [f"kit {cut}", f"papaia-kit/{cut}", f"papaia_kit-{cut}", f"papaia-kit-{cut}"]
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True
    ).stdout.split(b"\0")
    hits = []
    for raw in tracked:
        name = raw.decode("utf-8")
        if not name or name == "CHANGELOG.md" or name.endswith((".whl", ".tgz")):
            continue
        path = ROOT / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        hits += [f"{name}: {word}" for word in old if word in text]
    assert hits == []


@pytest.mark.req("OP-10")
def test_kit_lock_names_the_first_release_and_the_vendored_wheel() -> None:
    lock = _toml("kit.lock")
    assert lock["version"] == VERSION
    assert lock["commit"] == COMMIT
    assert lock["source_date_epoch"] == SOURCE_DATE_EPOCH
    assert lock["files"] == [{"path": WHEEL, "sha256": _sha(WHEEL)}]
    assert papaia_kit.__version__ == VERSION


@pytest.mark.req("OP-10")
def test_only_the_vendored_version_stays_in_vendor() -> None:
    folders = sorted(p.name for p in (ROOT / "vendor" / "papaia-kit").iterdir())
    assert folders == [VERSION, "js", "testing"]
    wheels = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "vendor").rglob("*.whl"))
    assert wheels == [WHEEL]
    tarballs = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "vendor").rglob("*.tgz"))
    assert tarballs == [TARBALL]


@pytest.mark.req("OP-10")
def test_uv_lock_and_the_path_source_agree_with_kit_lock() -> None:
    uv_lock = _toml("uv.lock")
    (kit,) = [p for p in uv_lock["package"] if p["name"] == "papaia-kit"]
    assert kit["version"] == VERSION
    assert kit["source"] == {"path": WHEEL}
    assert kit["wheels"] == [
        {"filename": Path(WHEEL).name, "hash": f"sha256:{_sha(WHEEL)}"},
    ]
    project = _toml("pyproject.toml")
    assert f"papaia-kit=={VERSION}" in project["project"]["dependencies"]
    assert project["tool"]["uv"]["sources"]["papaia-kit"] == {"path": WHEEL}


@pytest.mark.req("OP-10")
def test_the_image_installs_and_labels_the_locked_kit() -> None:
    dockerfile = (ROOT / "docker" / "assist" / "Dockerfile").read_text(encoding="utf-8")
    folder = f"vendor/papaia-kit/{VERSION}"
    assert f"COPY {folder} /srv/{folder}\n" in dockerfile
    assert f'de.fidonis.platform-kit="{VERSION}"' in dockerfile
    requirements = (ROOT / "docker" / "assist" / "requirements.txt").read_text(encoding="utf-8")
    assert f"./{WHEEL} \\\n    --hash=sha256:{_sha(WHEEL)}" in requirements
    images = (ROOT / "docker" / "images.toml").read_text(encoding="utf-8")
    assert f'"{folder}"]' in images
    assert f"!{folder}\n" in (ROOT / ".dockerignore").read_text(encoding="utf-8")
    # The npm package is a tool of the design check, never part of the image.
    assert "papaia-kit/js" not in dockerfile + images
    for text in (dockerfile, requirements, images):
        assert "papaia-kit/0.2." not in text and 'platform-kit="0.2.' not in text


@pytest.mark.req("OP-10")
def test_kit_js_lock_names_the_npm_package_with_its_digest() -> None:
    lock = _toml("vendor/papaia-kit/js/kit-js.lock")
    assert lock["version"] == VERSION
    assert lock["commit"] == _toml("kit.lock")["commit"]
    assert lock["files"] == [{"path": TARBALL, "sha256": _sha(TARBALL)}]


@pytest.mark.req("OP-10")
def test_the_npm_package_is_the_kits_js_folder_with_its_licence() -> None:
    data = (ROOT / TARBALL).read_bytes()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        names = set(tar.getnames())
        manifest = tar.extractfile("package/package.json")
        assert manifest is not None
        package = json.loads(manifest.read())
    assert package["name"] == "@papaia/kit"
    assert package["version"] == VERSION
    assert {"package/LICENSE", "package/bin/pk-conform.ts", "package/package.json"} <= names
    assert all(n.startswith("package/") and ".." not in n.split("/") for n in names)
    # The peers in the versions the kit pins (contract/specimen.yaml), locked with integrity.
    specimen = yaml.safe_load((contract_dir() / "specimen.yaml").read_text(encoding="utf-8"))
    design = ROOT / "scripts" / "design"
    tools = json.loads((design / "package.json").read_text(encoding="utf-8"))
    assert tools["dependencies"] == {
        "axe-core": specimen["tools"]["axe_core"],
        "playwright-core": specimen["tools"]["playwright"],
    }
    assert package["peerDependencies"] == tools["dependencies"]
    locked = json.loads((design / "package-lock.json").read_text(encoding="utf-8"))
    for name, pinned in tools["dependencies"].items():
        entry = locked["packages"][f"node_modules/{name}"]
        assert entry["version"] == pinned
        assert entry["integrity"].startswith("sha512-")


@pytest.mark.req("OP-10")
def test_the_kit_is_mit_licensed_and_keeps_its_licence_files() -> None:
    """Kit 0.6.0 is MIT: no NOTICE duty; the vendored wheel and package keep their LICENSE."""
    with zipfile.ZipFile(ROOT / WHEEL) as wheel:
        names = set(wheel.namelist())
        meta = wheel.read(f"papaia_kit-{VERSION}.dist-info/METADATA").decode("utf-8")
    info = f"papaia_kit-{VERSION}.dist-info"
    assert {f"{info}/licenses/LICENSE", f"{info}/licenses/THIRD_PARTY_LICENSES.md"} <= names
    assert not any(n.upper().endswith("NOTICE") for n in names)
    assert "License-Expression: MIT" in meta.splitlines()
    assert metadata.metadata("papaia-kit")["License-Expression"] == "MIT"
    with tarfile.open(ROOT / TARBALL, mode="r:gz") as tar:
        package = set(tar.getnames())
    assert "package/LICENSE" in package
    assert not any(n.upper().endswith("NOTICE") for n in package)


@pytest.mark.req("OP-10")
def test_the_licence_list_names_the_kit_release_under_mit() -> None:
    text = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    assert f"papaia-kit {VERSION} (MIT" in text
    assert f"`@papaia/kit` {VERSION} (MIT" in text
    kit_lines = [line for line in text.splitlines() if "papaia-kit" in line or "papaia/kit" in line]
    assert kit_lines and not any("Apache-2.0" in line or "NOTICE" in line for line in kit_lines)
