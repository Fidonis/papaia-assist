"""Release round trip of the image on a throwaway registry (ASS-40, PLT-36).

The targets of the release run exactly as in the workflow: build both
platforms, list them, push only the pinned digest, sign the index and attach
the lists, then verify signature and list with the public key. A key that did
not sign is refused. Needs a container engine and buildx with both platforms;
run with `make test-images`. The registry listens on 127.0.0.1 only and holds
its data in memory; it is removed afterwards.

Environment: ASSIST_TEST_REGISTRY_NAME (container name), ASSIST_TEST_REGISTRY_PORT.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
import release_images as ri

ROOT = Path(__file__).resolve().parents[2]
NAME = os.environ.get("ASSIST_TEST_REGISTRY_NAME", "assist-test-registry")
PORT = int(os.environ.get("ASSIST_TEST_REGISTRY_PORT", "56590"))
PASSPHRASE_BYTES = 24

pytestmark = [pytest.mark.registry, pytest.mark.req("OP-01")]


def _pinned_tool(name: str) -> str:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    found = re.search(rf"^{name} \?= (\S+)$", makefile, re.M)
    assert found is not None, name
    return found[1]


def _run(command: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=3600
    )


def _make(target: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _run(["make", "--no-print-directory", target], env)


@pytest.fixture(scope="module")
def registry() -> Iterator[str]:
    started = _run(
        [
            "docker", "run", "-d", "--rm", "--name", NAME,
            "-p", f"127.0.0.1:{PORT}:5000",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
            "--read-only", "--tmpfs", "/var/lib/registry",
            _pinned_tool("REGISTRY_IMAGE"),
        ]
    )  # fmt: skip
    assert started.returncode == 0, started.stderr
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/v2/", timeout=2):  # noqa: S310
                    break
            except (urllib.error.URLError, OSError):
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)
        yield f"127.0.0.1:{PORT}/unpublished"
    finally:
        _run(["docker", "rm", "-f", NAME])


def _key_pair(directory: Path, passphrase: str) -> tuple[str, Path]:
    directory.mkdir()
    made = _run(
        [
            "docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--network", "none",
            "-e", "COSIGN_PASSWORD", "-v", f"{directory}:/keys", "-w", "/keys",
            _pinned_tool("COSIGN_IMAGE"), "generate-key-pair",
        ],
        {**os.environ, "COSIGN_PASSWORD": passphrase},
    )  # fmt: skip
    assert made.returncode == 0, made.stderr
    return (directory / "cosign.key").read_text(encoding="utf-8"), directory / "cosign.pub"


def test_the_pinned_image_is_pushed_signed_and_verified(registry: str, tmp_path: Path) -> None:
    config = ri.load_config(ROOT)
    image = config.images[0]
    pinned = ri.pinned_digest(ROOT, image)
    out = tmp_path / "images"
    env = {**os.environ, "IMAGE_OUT": str(out), "IMAGE_PUSH_PREFIX": registry}

    built = _make("image-build", env)
    assert built.returncode == 0, built.stderr[-2000:]
    assert f"{image.name}:{ri.release_version(ROOT)}@{pinned}" in built.stdout
    listed = _make("image-sbom", env)
    assert listed.returncode == 0, listed.stderr[-2000:]
    for arch in ("amd64", "arm64"):
        sbom = json.loads((out / f"papaia-assist.{arch}.cdx.json").read_text(encoding="utf-8"))
        assert sbom["bomFormat"] == "CycloneDX"
        assert sbom["components"]

    pushed = _make("image-push", env)
    assert pushed.returncode == 0, pushed.stderr[-2000:]
    ref = f"{registry}/papaia-assist@{pinned}"
    raw = _run(["docker", "buildx", "imagetools", "inspect", "--raw", ref])
    assert raw.returncode == 0, raw.stderr
    platforms = {
        (m["platform"]["os"], m["platform"]["architecture"])
        for m in json.loads(raw.stdout)["manifests"]
    }
    assert platforms == {("linux", "amd64"), ("linux", "arm64")}

    # The signing container reaches the loopback registry over the host network,
    # without a sign-in and without the public log.
    docker_config = tmp_path / "docker-config"
    docker_config.mkdir()
    (docker_config / "config.json").write_text("{}", encoding="utf-8")
    passphrase = os.urandom(PASSPHRASE_BYTES).hex()
    private, public = _key_pair(tmp_path / "release-key", passphrase)
    cosign_env = {
        **env,
        "DOCKER_CONFIG": str(docker_config),
        "DOCKER_RUN_OPTS": "--network host",
        "COSIGN_FLAGS": "--tlog-upload=false --allow-insecure-registry",
        "COSIGN_VERIFY_FLAGS": "--insecure-ignore-tlog=true --allow-insecure-registry",
        "COSIGN_PRIVATE_KEY": private,
        "COSIGN_PASSWORD": passphrase,
        "COSIGN_PUBLIC_KEY": str(public),
    }
    signed = _make("image-sign", cosign_env)
    assert signed.returncode == 0, signed.stderr[-2000:]
    assert private not in signed.stdout + signed.stderr
    assert passphrase not in signed.stdout + signed.stderr

    verified = _make("image-verify", cosign_env)
    assert verified.returncode == 0, verified.stderr[-2000:]
    assert "image-verify: signature and lists valid" in verified.stdout

    _, other = _key_pair(tmp_path / "other-key", os.urandom(PASSPHRASE_BYTES).hex())
    refused = _make("image-verify", {**cosign_env, "COSIGN_PUBLIC_KEY": str(other)})
    assert refused.returncode != 0
