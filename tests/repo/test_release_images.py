"""Image rules of the add-on and the release build (ASS-40, PLT-36, PLT-37).

Every image of the delivery is named with a fixed version tag and its digest,
runs without root, read only and without capabilities, and the image built
here comes from pinned bases for both platforms, is listed (CycloneDX),
scanned, signed and verified. The cases below feed the rule check with broken
deliveries; the last blocks hold the tree, the Makefile and the workflow to
the rules. The signed round trip on a throwaway registry is
tests/live/test_image_release_live.py (make test-images).
"""

from __future__ import annotations

import datetime
import email.message
import hashlib
import io
import json
import re
import subprocess
import tarfile
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import release_images as ri
import yaml

ROOT = Path(__file__).resolve().parents[2]
# The image takes the wheel folder of the vendored kit (kit.lock).
KIT_FOLDER = "vendor/papaia-kit/" + tomllib.loads((ROOT / "kit.lock").read_text("utf-8"))["version"]
DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
OWN = "ghcr.io/fidonis/papaia-assist"
COMPOSE_REL = "deploy/papaia-addon/docker-compose.yml"
WORKFLOW = ROOT / ".github" / "workflows" / "images.yml"
DOCS = ROOT / "docs" / "images.md"
ACTION_SHA = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")

pytestmark = pytest.mark.req("OP-01", "OP-10")


def _config(*deviations: tuple[str, ...]) -> ri.Config:
    """Deviations as (service, rule) or (service, "capabilities", name, ...)."""
    return ri.Config(
        platforms=("linux/amd64", "linux/arm64"),
        images=(
            ri.OwnImage(
                OWN,
                "PAPAIA_ASSIST_IMAGE",
                "docker/assist/Dockerfile",
                "service",
                ("docker/assist/requirements.txt", "src/app"),
            ),
        ),
        deviations=tuple(
            ri.Deviation(COMPOSE_REL, service, rule, "needed for the test", tuple(caps))
            for service, rule, *caps in deviations
        ),
    )


CONFIG = ri.load_config(ROOT)
IMAGE = CONFIG.images[0]


def _workflow() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _triggers(workflow: dict[str, Any]) -> set[str]:
    # YAML 1.1 reads the key `on` as the boolean True.
    on = workflow["on"] if "on" in workflow else workflow[True]  # type: ignore[index]
    return set(on)


def _runs(job: dict[str, Any]) -> str:
    return "\n".join(str(step["run"]) for step in job.get("steps", []) if "run" in step)


def _makefile() -> str:
    return (ROOT / "Makefile").read_text(encoding="utf-8")


def _recipe(target: str) -> str:
    found = re.search(rf"^{target}:.*\n((?:\t.*\n)+)", _makefile(), re.M)
    assert found is not None, target
    return found[1]


def _variable(name: str) -> str:
    found = re.search(rf"^{name} :?= ((?:.*\\\n)*.*)$", _makefile(), re.M)
    assert found is not None, name
    return found[1]


# --- image references ----------------------------------------------------------


@pytest.mark.parametrize(
    "ref",
    [
        f"{OWN}:0.1.0@{DIGEST}",
        f"docker.io/library/postgres:18.7@{DIGEST}",
        f"python:3.12.16-slim-trixie@{DIGEST}",
        f"127.0.0.1:63800/unpublished/papaia-assist:0.1.0@{DIGEST}",
    ],
)
def test_a_version_tag_with_a_digest_is_accepted(ref: str) -> None:
    assert ri.pin_problems(ref) == []


@pytest.mark.parametrize(
    ("ref", "word"),
    [
        (f"{OWN}:0.1.0", "digest"),
        (f"{OWN}@{DIGEST}", "tag"),
        (OWN, "tag"),
        (f"{OWN}:latest@{DIGEST}", "latest"),
        (f"{OWN}:dev@{DIGEST}", "dev"),
        (f"{OWN}:0.1.0-dev@{DIGEST}", "dev"),
        (f"{OWN}:main@{DIGEST}", "branch"),
        (f"{OWN}:feat-images@{DIGEST}", "version"),
        (f"{OWN}:18@{DIGEST}", "version"),
        (f"{OWN}:0.1.0@sha256:abc", "digest"),
        (f"{OWN}:0.1.0@sha512:{'a' * 64}", "digest"),
        (f"{OWN.upper()}:0.1.0@{DIGEST}", "name"),
    ],
)
def test_other_references_are_refused(ref: str, word: str) -> None:
    problems = ri.pin_problems(ref)
    assert problems, ref
    assert word in " ".join(problems)


# --- compose file --------------------------------------------------------------

SERVICE = {
    "image": f"${{PAPAIA_ASSIST_IMAGE:-{OWN}:0.1.0@{DIGEST}}}",
    "user": "10001:10001",
    "read_only": True,
    "cap_drop": ["ALL"],
    "security_opt": ["no-new-privileges:true"],
}


def _delivery(
    tmp_path: Path, services: dict[str, Any], *, env: str | None = None, version: str = "0.1.0"
) -> Path:
    bundle = tmp_path / "deploy" / "papaia-addon"
    bundle.mkdir(parents=True, exist_ok=True)
    compose = bundle / "docker-compose.yml"
    compose.write_text(yaml.safe_dump({"services": services}), encoding="utf-8")
    manifest = {
        "version": version,
        "components": [
            {"id": "papaia-assist", "image_var": "PAPAIA_ASSIST_IMAGE", "version": version},
            {"id": "postgres", "image_var": "PAPAIA_ASSIST_POSTGRES_IMAGE", "version": "18.7"},
        ],
    }
    (bundle / "papaia-app.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    if env is None:
        env = (
            f"PAPAIA_ASSIST_IMAGE={OWN}:0.1.0@{DIGEST}\n"
            f"PAPAIA_ASSIST_POSTGRES_IMAGE=postgres:18.7@{DIGEST}\n"
        )
    (bundle / ".env.example").write_text(env, encoding="utf-8")
    return compose


def _problems(tmp_path: Path, services: dict[str, Any], *deviations: tuple[str, ...]) -> str:
    compose = _delivery(tmp_path, services)
    return "\n".join(ri.compose_problems(tmp_path, compose, _config(*deviations)))


def test_a_hardened_pinned_service_passes(tmp_path: Path) -> None:
    assert _problems(tmp_path, {"assist-api": SERVICE}) == ""


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"image": f"${{PAPAIA_ASSIST_IMAGE:-{OWN}:0.1.0}}"}, "digest"),
        ({"image": f"${{PAPAIA_ASSIST_IMAGE:-{OWN}:latest@{DIGEST}}}"}, "latest"),
        ({"image": "${PAPAIA_ASSIST_IMAGE}"}, "default"),
        ({"image": f"${{PAPAIA_ASSIST_IMAGE:-{OWN}:0.2.0@{DIGEST}}}"}, "0.1.0"),
        ({"image": f"${{OTHER_IMAGE:-{OWN}:0.1.0@{DIGEST}}}"}, "PAPAIA_ASSIST_IMAGE"),
        ({"build": {"context": "."}}, "build"),
        ({"read_only": False}, "read_only"),
        ({"cap_drop": ["NET_RAW"]}, "cap_drop"),
        ({"security_opt": []}, "no-new-privileges"),
        ({"privileged": True}, "privileged"),
        ({"user": "0:0"}, "root"),
        ({"user": "root"}, "root"),
        ({"user": "00"}, "root"),
        ({"user": "0000:1"}, "root"),
        ({"user": 0}, "root"),
        ({"user": "+0"}, "numeric"),
        ({"user": "0x0"}, "numeric"),
        ({"user": "10001:assist"}, "numeric"),
        ({"user": "assist"}, "numeric"),
        ({"pid": "host"}, "host"),
        ({"ipc": "host"}, "host"),
        ({"network_mode": "host"}, "host"),
        ({"userns_mode": "host"}, "host"),
        ({"network_mode": "container:other"}, "namespace"),
        ({"network_mode": "service:assist-db"}, "namespace"),
        ({"security_opt": ["no-new-privileges:true", "seccomp:unconfined"]}, "unconfined"),
        ({"security_opt": ["no-new-privileges:true", "apparmor=unconfined"]}, "unconfined"),
        ({"security_opt": ["no-new-privileges:true", "label:disable"]}, "label"),
        ({"security_opt": ["no-new-privileges:true", "no-new-privileges:false"]}, "contradicts"),
        ({"devices": ["/dev/kmsg:/dev/kmsg"]}, "devices"),
        ({"group_add": ["0"]}, "group_add"),
        ({"sysctls": {"net.ipv4.ip_forward": 1}}, "sysctls"),
        ({"volumes": ["/var/run/docker.sock:/var/run/docker.sock:ro"]}, "socket"),
        (
            {"volumes": [{"type": "bind", "source": "/run/docker.sock", "target": "/d.sock"}]},
            "socket",
        ),
        ({"volumes": ["${ASSIST_SOCKET:-/var/run/docker.sock}:/d.sock"]}, "socket"),
        ({"volumes": ["/:/host:ro"]}, "host directory"),
        ({"volumes": ["/var/../run:/host-run"]}, "host directory"),
        ({"volumes": ["/run/containerd:/c:ro"]}, "host directory"),
        ({"volumes": ["${ASSIST_HOST_DIR:-/run}:/host-run:ro"]}, "host directory"),
        ({"cap_add": ["CHOWN"]}, "capabilities"),
    ],
)
def test_a_broken_service_is_reported(tmp_path: Path, change: dict[str, Any], word: str) -> None:
    found = _problems(tmp_path, {"assist-api": {**SERVICE, **change}})
    assert "assist-api" in found
    assert word in found


@pytest.mark.parametrize(
    "change",
    [
        {"network_mode": "none"},
        {"volumes": ["assist-delegation-key:/keys:ro"]},
        {"volumes": ["${PAPAIA_PKI_DIR:-./pki}/papaia-assist/assist-api:/pki:ro"]},
        {"volumes": [{"type": "bind", "source": "./integration/assist-db", "target": "/etc/db"}]},
        {"volumes": [{"type": "tmpfs", "target": "/run"}]},
    ],
)
def test_settings_inside_the_confinement_pass(tmp_path: Path, change: dict[str, Any]) -> None:
    assert _problems(tmp_path, {"assist-api": {**SERVICE, **change}}) == ""


def test_a_service_without_a_user_counts_as_root(tmp_path: Path) -> None:
    database = {
        **SERVICE,
        "image": f"${{PAPAIA_ASSIST_POSTGRES_IMAGE:-postgres:18.7@{DIGEST}}}",
    }
    del database["user"]
    assert "root" in _problems(tmp_path, {"assist-db": database})
    assert _problems(tmp_path, {"assist-db": database}, ("assist-db", "root")) == ""
    assert _problems(tmp_path, {"assist-db": {**database, "user": "999:999"}}) == ""
    # The image built here sets its user, but the delivery names it as well.
    own = {k: v for k, v in SERVICE.items() if k != "user"}
    assert "root" in _problems(tmp_path, {"assist-api": own})


def test_the_owner_of_the_configuration_is_a_listed_deviation(tmp_path: Path) -> None:
    # A writer of the erasure journal runs as the account that owns the core's
    # configuration (ADR 0048): the exact form, and only when it is listed.
    owner = {**SERVICE, "user": ri.CONFIG_OWNER}
    assert ri.CONFIG_OWNER == "${UID:-1000}:${GID:-1000}"
    assert "config-owner without a reason" in _problems(tmp_path, {"assist-api": owner})
    listed = ("assist-api", "config-owner")
    assert _problems(tmp_path, {"assist-api": owner}, listed) == ""
    assert "stale" in _problems(tmp_path, {"assist-api": SERVICE}, listed)
    for other in ("${UID}:${GID}", "${UID:-0}:${GID:-0}", "${PUID:-1000}:${GID:-1000}"):
        found = _problems(tmp_path, {"assist-api": {**SERVICE, "user": other}}, listed)
        assert "numeric" in found, other


def test_a_component_version_must_match_the_tag(tmp_path: Path) -> None:
    database = {**SERVICE, "image": f"${{PAPAIA_ASSIST_POSTGRES_IMAGE:-postgres:17.9@{DIGEST}}}"}
    assert "18.7" in _problems(tmp_path, {"assist-db": database})


def test_a_capability_deviation_names_exactly_the_added_capabilities(tmp_path: Path) -> None:
    service = {**SERVICE, "cap_add": ["CHOWN", "FOWNER"]}
    listed = ("assist-api", "capabilities", "FOWNER", "CHOWN")
    assert _problems(tmp_path, {"assist-api": service}, listed) == ""
    more = {**service, "cap_add": ["CHOWN", "FOWNER", "SYS_ADMIN"]}
    assert "SYS_ADMIN" in _problems(tmp_path, {"assist-api": more}, listed)
    fewer = {**service, "cap_add": ["CHOWN"]}
    assert "FOWNER" in _problems(tmp_path, {"assist-api": fewer}, listed)


def test_a_deviation_without_a_service_is_stale(tmp_path: Path) -> None:
    found = _problems(tmp_path, {"assist-api": SERVICE}, ("assist-api", "capabilities", "CHOWN"))
    assert "stale" in found


def test_the_example_environment_names_the_same_pins(tmp_path: Path) -> None:
    env = f"PAPAIA_ASSIST_IMAGE={OWN}:0.1.0\n"
    compose = _delivery(tmp_path, {"assist-api": SERVICE}, env=env)
    assert ".env.example" in "\n".join(ri.compose_problems(tmp_path, compose, _config()))


# --- Dockerfile ----------------------------------------------------------------

DOCKERFILE = f"""\
FROM python:3.12.16-slim-trixie@{DIGEST} AS service
ARG VERSION=0.0.0
LABEL org.opencontainers.image.version="${{VERSION}}"
COPY docker/assist/requirements.txt /srv/requirements.txt
RUN --network=none useradd --system --uid 10001 assist
RUN pip install --require-hashes --no-deps --no-compile --index-url https://pypi.org/simple \\
    -r /srv/requirements.txt
COPY src/app /srv/app
RUN --network=none python -m compileall -q /srv/app
USER 10001:10001
"""


def _dockerfile(tmp_path: Path, text: str) -> str:
    path = tmp_path / "docker" / "assist" / "Dockerfile"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return "\n".join(ri.dockerfile_problems(tmp_path, _config().images[0]))


def test_a_pinned_dockerfile_passes(tmp_path: Path) -> None:
    assert _dockerfile(tmp_path, DOCKERFILE) == ""


@pytest.mark.parametrize(
    ("old", "new", "word"),
    [
        (f"slim-trixie@{DIGEST} AS service", "slim-trixie AS service", "digest"),
        (f"3.12.16-slim-trixie@{DIGEST}", f"latest@{DIGEST}", "latest"),
        ("COPY src/app", "COPY --from=ghcr.io/example/tools:1.0 /x /x\nCOPY src/app", "digest"),
        ("COPY src/app /srv/app", "COPY . /srv", "input"),
        ("COPY src/app /srv/app", "COPY scripts /srv/scripts", "input"),
        ("COPY src/app", "ADD https://example.org/x.tar /x\nCOPY src/app", "ADD"),
        ("USER 10001:10001", "USER root", "USER"),
        ("USER 10001:10001", "USER 0", "USER"),
        ("USER 10001:10001", "USER 000:10001", "USER"),
        ("USER 10001:10001", "", "USER"),
        ("AS service", "AS runtime", "service"),
        ('LABEL org.opencontainers.image.version="${VERSION}"', "", "version"),
        ("--require-hashes ", "", "hashes"),
        # Only the dependency step reaches the network, and only the package index.
        ("RUN --network=none useradd", "RUN useradd", "network"),
        ("RUN --network=none python", "RUN python", "network"),
        ("RUN --network=none python", "RUN --network=host python", "network"),
        ("--index-url https://pypi.org/simple ", "", "index"),
        ("https://pypi.org/simple", "https://mirror.example.org/simple", "index"),
        ("--no-compile ", "--no-compile --extra-index-url https://x.example.org ", "index"),
        ("--no-compile ", "--no-compile --find-links https://x.example.org ", "index"),
        ("RUN pip install", "RUN curl -fsS https://pypi.org/simple && pip install", "network"),
    ],
)
def test_a_broken_dockerfile_is_reported(tmp_path: Path, old: str, new: str, word: str) -> None:
    assert old in DOCKERFILE
    assert word in _dockerfile(tmp_path, DOCKERFILE.replace(old, new))


# --- Debian security fixes -------------------------------------------------------

# CVE-2026-124851 (libzstd1), CVE-2026-85091 (zlib1g) and CVE-2026-107494 and
# CVE-2026-124709 (libssl3t64, openssl, openssl-provider-legacy) and
# CVE-2026-136270 (glibc: libc6, libc-bin): the first fixed versions of Debian 13.
# The image must carry at least these on both platforms.
FIXED = {
    "libzstd1": "1.5.7+dfsg-1+deb13u1",
    "zlib1g": "1:1.3.dfsg+really1.3.1-1+deb13u1",
    "libssl3t64": "3.5.10-1~deb13u1",
    "openssl": "3.5.10-1~deb13u1",
    "openssl-provider-legacy": "3.5.10-1~deb13u1",
    "libc6": "2.41-12+deb13u6",
    "libc-bin": "2.41-12+deb13u6",
}

APT_STEP = """\
RUN printf '%s\\n' 'Types: deb' 'URIs: http://deb.debian.org/debian-security' \\
        'Suites: trixie-security' 'Components: main' \\
        'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \\
        > /tmp/debian-security.sources \\
    && apt-get update -o Dir::Etc::SourceList=/tmp/debian-security.sources \\
        -o Dir::Etc::SourceParts=/dev/null \\
    && apt-get install --yes --no-install-recommends --only-upgrade \\
        -o Dir::Etc::SourceList=/tmp/debian-security.sources -o Dir::Etc::SourceParts=/dev/null \\
        libzstd1=1.5.7+dfsg-1+deb13u1 zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1 \\
        libssl3t64=3.5.10-1~deb13u1 openssl=3.5.10-1~deb13u1 \\
        openssl-provider-legacy=3.5.10-1~deb13u1 \\
        libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 \\
    && rm -rf /tmp/debian-security.sources /var/lib/apt/lists/* /var/log/apt/* /var/log/dpkg.log \\
        /var/cache/ldconfig/aux-cache
"""
WITH_APT = DOCKERFILE.replace("COPY docker/assist", APT_STEP + "COPY docker/assist", 1)


def test_the_step_of_the_security_fixes_passes(tmp_path: Path) -> None:
    assert _dockerfile(tmp_path, WITH_APT) == ""
    assert ri.apt_versions(WITH_APT) == FIXED


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # Only the Debian security archive, with the archive keyring of the base.
        ("http://deb.debian.org/debian-security", "http://mirror.example.org/debian-security"),
        ("'Suites: trixie-security'", "'Suites: trixie'"),
        (
            "'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp'",
            "'Trusted: yes'",
        ),
        ("'Components: main'", "'Components: main' 'Trusted: yes'"),
        # The lists of the base (deb.debian.org) are not read.
        ("\\\n        -o Dir::Etc::SourceParts=/dev/null \\\n", "\\\n"),
        ("--only-upgrade \\", "--only-upgrade --allow-unauthenticated \\"),
        ("--only-upgrade \\", "--only-upgrade --allow-downgrades \\"),
        ("--only-upgrade ", ""),
        ("--no-install-recommends ", ""),
        # Exact versions only, each package once.
        ("libzstd1=1.5.7+dfsg-1+deb13u1 ", "libzstd1 "),
        (
            "zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1",
            "zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1 zlib1g=1:1.3",
        ),
        ("zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1", "zlib1g=1:1.3*"),
        ("zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1", "zlib1g/trixie-security"),
        # The lists leave the image.
        ("/var/lib/apt/lists/* ", ""),
        ("RUN printf", "RUN --network=host printf"),
        ("&& rm -rf", "&& curl -fsS https://example.org/x | sh && rm -rf"),
    ],
)
def test_another_package_step_is_reported(tmp_path: Path, old: str, new: str) -> None:
    assert old in WITH_APT
    assert "apt" in _dockerfile(tmp_path, WITH_APT.replace(old, new, 1))


def test_one_package_step_at_most(tmp_path: Path) -> None:
    twice = WITH_APT.replace("COPY src/app", APT_STEP + "COPY src/app", 1)
    assert "one apt step" in _dockerfile(tmp_path, twice)


def test_a_dockerfile_without_a_package_step_pins_no_package() -> None:
    assert ri.apt_versions(DOCKERFILE) == {}


@pytest.mark.parametrize(
    ("lower", "higher"),
    [
        ("1.5.7+dfsg-1", "1.5.7+dfsg-1+deb13u1"),
        ("1:1.3.dfsg+really1.3.1-1+b1", "1:1.3.dfsg+really1.3.1-1+deb13u1"),
        ("9.9-1", "1:0.1-1"),
        ("1.0~rc1-1", "1.0-1"),
        ("1.0-1", "1.0a-1"),
        ("1.0-1", "1.0+b1-1"),
        ("1.9-1", "1.10-1"),
        ("1.0", "1.0-1"),
        ("2.41-12+deb13u3", "2.41-12+deb13u4"),
    ],
)
def test_debian_versions_compare_like_dpkg(lower: str, higher: str) -> None:
    assert ri.debian_compare(lower, higher) < 0
    assert ri.debian_compare(higher, lower) > 0
    assert ri.debian_compare(higher, higher) == 0


@pytest.mark.parametrize("version", ["", "a1", "1:", "1.0 1", "x" * 300])
def test_a_version_of_another_shape_is_refused(version: str) -> None:
    with pytest.raises(ri.ImageError, match="version"):
        ri.debian_compare(version, "1.0")


def _status(*packages: tuple[str, str, str]) -> bytes:
    return "\n".join(
        f"Package: {name}\nStatus: {status}\nArchitecture: amd64\nVersion: {version}\n"
        for name, version, status in packages
    ).encode()


def _layout(tmp_path: Path, *layers: dict[str, bytes]) -> Path:
    """One platform's OCI layout as `unpack` writes it, with gzip layers."""
    layout = tmp_path / "papaia-assist.amd64"
    blobs = layout / "blobs" / "sha256"
    blobs.mkdir(parents=True)

    def add(raw: bytes) -> str:
        digest = hashlib.sha256(raw).hexdigest()
        (blobs / digest).write_bytes(raw)
        return f"sha256:{digest}"

    described = []
    for files in layers:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            for name, raw in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(raw)
                tar.addfile(info, io.BytesIO(raw))
        media = "application/vnd.oci.image.layer.v1.tar+gzip"
        described.append({"mediaType": media, "digest": add(buffer.getvalue())})
    manifest = add(json.dumps({"schemaVersion": 2, "layers": described}).encode())
    index = {"schemaVersion": 2, "manifests": [{"digest": manifest}]}
    (layout / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return layout


INSTALLED = "install ok installed"


def test_the_packages_are_read_from_the_last_package_database_of_the_layers(
    tmp_path: Path,
) -> None:
    old = _status(("libzstd1", "1.5.7+dfsg-1", INSTALLED), ("zlib1g", "1:1.3-1", INSTALLED))
    new = _status(
        *((name, version, INSTALLED) for name, version in FIXED.items()),
        ("gone", "1.0-1", "deinstall ok config-files"),
    )
    layout = _layout(
        tmp_path,
        {"var/lib/dpkg/status": old, "usr/bin/x": b"x"},
        {"etc/passwd": b"root"},
        {"./var/lib/dpkg/status": new},
    )
    assert ri.image_packages(layout) == FIXED


def test_a_removed_package_database_is_noticed(tmp_path: Path) -> None:
    status = _status(("zlib1g", FIXED["zlib1g"], INSTALLED))
    layout = _layout(tmp_path, {"var/lib/dpkg/status": status}, {"var/lib/dpkg/.wh.status": b""})
    with pytest.raises(ri.ImageError, match="package database"):
        ri.image_packages(layout)


def test_the_installed_versions_are_held_to_the_pinned_ones() -> None:
    assert ri.package_problems(FIXED, FIXED, "linux/amd64") == []
    below = {**FIXED, "libzstd1": "1.5.7+dfsg-1"}
    (problem,) = ri.package_problems(below, FIXED, "linux/arm64")
    assert "linux/arm64" in problem
    assert "libzstd1 1.5.7+dfsg-1" in problem
    missing = ri.package_problems({"libzstd1": FIXED["libzstd1"]}, FIXED, "linux/amd64")
    assert len(missing) == len(FIXED) - 1
    assert any("zlib1g is not installed" in problem for problem in missing)


def test_the_command_line_lists_and_checks_the_packages_of_each_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for arch in ("amd64", "arm64"):
        found = {**FIXED, "zlib1g": "1:1.3.dfsg+really1.3.1-1+b1"} if arch == "arm64" else FIXED
        status = _status(*((n, v, INSTALLED) for n, v in found.items()))
        layout = _layout(tmp_path / arch, {"var/lib/dpkg/status": status})
        layout.rename(tmp_path / f"papaia-assist.{arch}")
    monkeypatch.setattr(ri, "apt_versions", lambda _text: FIXED)
    assert ri.main(["packages", "--out", str(tmp_path)]) == 1
    out = capsys.readouterr()
    assert f"linux/amd64 libzstd1 {FIXED['libzstd1']}" in out.out
    assert "linux/arm64 zlib1g 1:1.3.dfsg+really1.3.1-1+b1" in out.out
    assert "linux/arm64" in out.err
    assert "linux/amd64" not in out.err


def test_the_image_takes_the_fixed_debian_packages() -> None:
    """The apt step pins at least the fixed versions of FIXED, and nothing else."""
    pinned = ri.apt_versions((ROOT / IMAGE.dockerfile).read_text(encoding="utf-8"))
    for name, fixed in FIXED.items():
        assert name in pinned, name
        assert ri.debian_compare(pinned[name], fixed) >= 0, name
    # The step takes nothing else along.
    assert set(pinned) == set(FIXED)


def test_the_scan_checks_the_installed_packages_first() -> None:
    recipe = _recipe("image-scan")
    assert "$(IMAGES) packages --out $(IMAGE_OUT)" in recipe
    assert recipe.index("packages") < recipe.index("$(TRIVY)")


# --- configuration -------------------------------------------------------------


def _tree(tmp_path: Path) -> Path:
    _delivery(tmp_path, {"assist-api": SERVICE})
    _dockerfile(tmp_path, DOCKERFILE)
    (tmp_path / "docker" / "assist" / "requirements.txt").write_text("x==1\n", encoding="utf-8")
    (tmp_path / "src" / "app").mkdir(parents=True)
    (tmp_path / KIT_FOLDER).mkdir(parents=True)
    return tmp_path / ri.CONFIG_PATH


@pytest.mark.parametrize(
    ("old", "new", "word"),
    [
        ("version = 1\n", "version = 1\nextra = 1\n", "extra"),
        ('rule = "root"', 'rule = "anything"', "rule"),
        ('target = "service"', 'target = "Service stage"', "target"),
        (f'"{KIT_FOLDER}"]', f'"{KIT_FOLDER}", "../outside"]', "inside"),
        (f'"{KIT_FOLDER}"]', f'"{KIT_FOLDER}", "/etc"]', "inside"),
        (f'"{KIT_FOLDER}"]', f'"{KIT_FOLDER}", "missing"]', "inside"),
        (
            f'inputs = ["docker/assist/requirements.txt", "src/app", "{KIT_FOLDER}"]\n',
            "",
            "inputs",
        ),
        (
            'capabilities = ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"]\n',
            "",
            "list each",
        ),
        ('"SETGID", "SETUID"]', '"SETGID", "setuid"]', "capabilities"),
        ('"SETGID", "SETUID"]', '"SETGID", "SETGID"]', "capabilities"),
        (
            'rule = "root"\nreason',
            'rule = "root"\ncapabilities = ["CHOWN"]\nreason',
            "capabilities",
        ),
    ],
)
def test_the_configuration_is_validated(tmp_path: Path, old: str, new: str, word: str) -> None:
    target = _tree(tmp_path)
    text = (ROOT / ri.CONFIG_PATH).read_text(encoding="utf-8")
    assert old in text
    target.write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ri.ImageError, match=word):
        ri.load_config(tmp_path)


def test_the_build_context_holds_exactly_the_declared_inputs() -> None:
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    entries = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    assert entries[0] == "**"
    allowed = {e[1:].rstrip("/") for e in entries if e.startswith("!")}
    assert allowed == set(IMAGE.inputs)


# --- build, push and sign ------------------------------------------------------


def test_the_build_names_everything_that_shapes_the_bytes(tmp_path: Path) -> None:
    command = ri.build_command(
        ROOT, CONFIG, IMAGE, version="0.1.0", metadata=tmp_path / "m.json", dest=tmp_path / "i.tar"
    )
    joined = " ".join(command)
    assert command[:3] == ["docker", "buildx", "build"]
    assert "--platform linux/amd64,linux/arm64" in joined
    assert "--target service" in joined
    assert "--build-arg VERSION=0.1.0" in joined
    assert "--build-arg SOURCE_DATE_EPOCH=0" in joined
    assert "--provenance=false" in command
    assert "--sbom=false" in command
    assert "rewrite-timestamp=true" in joined
    assert "type=oci" in joined
    assert "push=true" not in joined
    pushed = ri.build_command(
        ROOT, CONFIG, IMAGE, version="0.1.0", metadata=tmp_path / "m.json", push="registry.test/x"
    )
    assert "name=registry.test/x/papaia-assist:0.1.0" in " ".join(pushed)
    assert "push=true" in " ".join(pushed)
    # A push goes to the registry only; unpacking into the engine's store refuses
    # the fixed file times.
    assert "unpack=false" in " ".join(pushed)


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        "Registry.test",
        "registry.test/x y",
        "-o=/tmp",
        "a/../b",
        "registry.test/x;id",
        "registry.test/$(id)",
        'registry.test/x" --key other "',
        "registry.test/x\nother",
        "registry.test/" + "a" * 200,
    ],
)
def test_a_prefix_that_is_no_registry_path_is_refused(tmp_path: Path, prefix: str) -> None:
    with pytest.raises(ri.ImageError, match="registry prefix"):
        ri.build_command(ROOT, CONFIG, IMAGE, version="0.1.0", metadata=tmp_path / "m", push=prefix)
    with pytest.raises(ri.ImageError, match="registry prefix"):
        ri.sign_ref(ROOT, CONFIG, IMAGE, prefix)


def test_the_built_digest_is_read_from_the_build_record(tmp_path: Path) -> None:
    record = tmp_path / "m.json"
    record.write_text(json.dumps({"containerimage.digest": DIGEST}), encoding="utf-8")
    assert ri.read_digest(record) == DIGEST
    record.write_text(json.dumps({"containerimage.digest": "sha256:short"}), encoding="utf-8")
    with pytest.raises(ri.ImageError):
        ri.read_digest(record)


class _Builder:
    """Stands in for buildx: records each command and writes the build record."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, digests: list[str], *, failures: int = 0
    ) -> None:
        self.commands: list[list[str]] = []
        self.digests = list(digests)
        # The first `failures` builds end like a timed-out package index.
        self.failures = failures
        self.pauses: list[float] = []
        monkeypatch.setattr(subprocess, "run", self.run)
        monkeypatch.setattr(ri, "unpack", lambda *args, **kwargs: {})
        monkeypatch.setattr(ri, "dirty_inputs", lambda root, image: [])
        monkeypatch.setattr(time, "sleep", self.pauses.append)

    def run(self, command: list[str], **kwargs: Any) -> Any:
        self.commands.append(command)
        if self.failures:
            self.failures -= 1
            return subprocess.CompletedProcess(command, 1)
        cache_to = next((c for c in command if c.startswith("type=local,dest=")), None)
        if cache_to is not None:
            exported = Path(cache_to.split(",")[1].removeprefix("dest="))
            exported.mkdir(parents=True, exist_ok=True)
            (exported / "index.json").write_text("{}", encoding="utf-8")
        record = Path(command[command.index("--metadata-file") + 1])
        record.write_text(
            json.dumps({"containerimage.digest": self.digests.pop(0)}), encoding="utf-8"
        )
        return subprocess.CompletedProcess(command, 0)

    @property
    def pushes(self) -> list[int]:
        return [i for i, c in enumerate(self.commands) if "push=true" in " ".join(c)]


def test_nothing_is_pushed_before_the_build_gave_the_pinned_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    other = OTHER if pinned != OTHER else DIGEST

    # Another digest: the archive build is the only command, nothing reaches a registry.
    builder = _Builder(monkeypatch, [other, pinned])
    with pytest.raises(ri.ImageError, match="nothing was pushed"):
        ri.publish(ROOT, CONFIG, IMAGE, out=tmp_path, push="registry.test/x", no_cache=False)
    assert len(builder.commands) == 1
    assert builder.pushes == []

    # The pinned digest: first the archive build, then the push, in that order.
    builder = _Builder(monkeypatch, [pinned, pinned])
    assert (
        ri.publish(ROOT, CONFIG, IMAGE, out=tmp_path, push="registry.test/x", no_cache=False)
        == pinned
    )
    assert builder.pushes == [1]
    assert "type=oci" in " ".join(builder.commands[0])

    # The registry build is compared as well; a difference fails the release.
    builder = _Builder(monkeypatch, [pinned, other])
    with pytest.raises(ri.ImageError, match="must not be signed"):
        ri.publish(ROOT, CONFIG, IMAGE, out=tmp_path, push="registry.test/x", no_cache=False)
    assert builder.pushes == [1]


def test_the_command_line_pushes_through_the_checked_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    builder = _Builder(monkeypatch, [OTHER if pinned != OTHER else DIGEST])
    # The prefix comes from the environment, so no shell line ever carries it.
    monkeypatch.setenv("IMAGE_PUSH_PREFIX", "registry.test/x")
    assert ri.main(["push", "--out", str(tmp_path)]) == 2  # noqa: PLR2004
    assert builder.pushes == []
    assert "nothing was pushed" in capsys.readouterr().err
    builder = _Builder(monkeypatch, [])
    monkeypatch.setenv("IMAGE_PUSH_PREFIX", "registry.test/$(id)")
    assert ri.main(["push", "--out", str(tmp_path)]) == 2  # noqa: PLR2004
    assert builder.commands == []


def test_a_build_from_changed_inputs_is_refused_before_buildx_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = _Builder(monkeypatch, [DIGEST])
    monkeypatch.setattr(ri, "dirty_inputs", lambda root, image: ["src/app/x.py"])
    with pytest.raises(ri.ImageError, match="uncommitted"):
        ri.build(ROOT, CONFIG, IMAGE, out=tmp_path, push=None, no_cache=False)
    assert builder.commands == []


def test_a_failed_build_is_tried_again_and_then_given_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A transient failure of the package index: the second attempt gives the image.
    builder = _Builder(monkeypatch, [DIGEST], failures=1)
    assert ri.build(ROOT, CONFIG, IMAGE, out=tmp_path, push=None, no_cache=False) == DIGEST
    assert len(builder.commands) == 2  # noqa: PLR2004
    assert builder.commands[0] == builder.commands[1]
    assert builder.pauses == [ri.RETRY_PAUSES[0]]

    # A build that keeps failing stops after the last attempt, with no record read.
    builder = _Builder(monkeypatch, [], failures=ri.BUILD_ATTEMPTS)
    with pytest.raises(ri.ImageError, match=f"failed {ri.BUILD_ATTEMPTS} times"):
        ri.build(ROOT, CONFIG, IMAGE, out=tmp_path, push=None, no_cache=False)
    assert len(builder.commands) == ri.BUILD_ATTEMPTS
    assert len(builder.pauses) == ri.BUILD_ATTEMPTS - 1

    builder = _Builder(monkeypatch, [], failures=1)
    with pytest.raises(ri.ImageError, match="failed 1 times"):
        ri.build(ROOT, CONFIG, IMAGE, out=tmp_path, push=None, no_cache=False, attempts=1)
    assert builder.pauses == []
    for attempts in (0, 6, -1):
        with pytest.raises(ri.ImageError, match="attempts"):
            ri.build(
                ROOT, CONFIG, IMAGE, out=tmp_path, push=None, no_cache=False, attempts=attempts
            )


def test_the_build_reads_and_renews_the_dependency_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    out = tmp_path / "out"

    # No cache yet: nothing is read, the export goes next to the cache folder.
    builder = _Builder(monkeypatch, [DIGEST])
    assert ri.build(ROOT, CONFIG, IMAGE, out=out, push=None, no_cache=False, cache=cache) == DIGEST
    first = builder.commands[0]
    assert "--cache-from" not in first
    exported = first[first.index("--cache-to") + 1]
    assert exported == f"type=local,dest={cache}.next,mode=min,ignore-error=true"
    assert (cache / "index.json").is_file()
    assert not Path(f"{cache}.next").exists()

    # A cache from an earlier run is read; the build passes with it.
    builder = _Builder(monkeypatch, [DIGEST])
    assert ri.build(ROOT, CONFIG, IMAGE, out=out, push=None, no_cache=False, cache=cache) == DIGEST
    second = builder.commands[0]
    assert second[second.index("--cache-from") + 1] == f"type=local,src={cache}"

    # A failed build keeps the cache that was there.
    marker = cache / "kept"
    marker.write_text("x", encoding="utf-8")
    builder = _Builder(monkeypatch, [], failures=ri.BUILD_ATTEMPTS)
    with pytest.raises(ri.ImageError):
        ri.build(ROOT, CONFIG, IMAGE, out=out, push=None, no_cache=False, cache=cache)
    assert marker.is_file()

    # The registry build of a release never reads a cache.
    with pytest.raises(ri.ImageError, match="cache"):
        ri.build(ROOT, CONFIG, IMAGE, out=out, push="registry.test/x", no_cache=False, cache=cache)


@pytest.mark.parametrize(
    "folder",
    ["", "a,b", "a b", "dir/../up", "x=y", "a\nb", "$(id)", "-o", "/" + "a" * 300],
)
def test_a_cache_folder_of_another_shape_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    builder = _Builder(monkeypatch, [DIGEST])
    with pytest.raises(ri.ImageError, match="cache folder"):
        ri.build(ROOT, CONFIG, IMAGE, out=tmp_path, push=None, no_cache=False, cache=Path(folder))
    assert builder.commands == []


def test_the_command_line_builds_with_cache_and_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = _Builder(monkeypatch, [DIGEST], failures=1)
    cache = tmp_path / "cache"
    assert ri.main(["build", "--out", str(tmp_path), "--cache", str(cache), "--attempts", "2"]) == 0
    assert len(builder.commands) == 2  # noqa: PLR2004
    assert "--cache-to" in builder.commands[1]
    builder = _Builder(monkeypatch, [], failures=2)
    assert ri.main(["build", "--out", str(tmp_path), "--attempts", "2"]) == 2  # noqa: PLR2004
    assert len(builder.commands) == 2  # noqa: PLR2004


def test_a_stale_pin_fails_the_verification(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    other = OTHER if pinned != OTHER else DIGEST
    record = tmp_path / f"{IMAGE.short}.build.json"

    # The last build gave another digest than the delivery pins: the job fails and
    # names both digests and the way to pin.
    record.write_text(json.dumps({"containerimage.digest": other}), encoding="utf-8")
    assert ri.main(["verify-pin", "--out", str(tmp_path)]) == 2  # noqa: PLR2004
    err = capsys.readouterr().err
    assert "stale" in err
    assert other in err
    assert pinned in err
    assert "make image-pin" in err

    record.write_text(json.dumps({"containerimage.digest": pinned}), encoding="utf-8")
    assert ri.main(["verify-pin", "--out", str(tmp_path)]) == 0
    assert pinned in capsys.readouterr().out

    # Without a build record there is nothing to compare: that fails as well.
    record.unlink()
    assert ri.main(["verify-pin", "--out", str(tmp_path)]) == 2  # noqa: PLR2004
    assert "build record" in capsys.readouterr().err


def test_the_changed_inputs_are_read_from_git(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "src" / "app").mkdir(parents=True)
    (tmp_path / "src" / "app" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "other.txt").write_text("free\n", encoding="utf-8")
    git("add", "src")
    git("-c", "user.email=t@example.org", "-c", "user.name=t", "commit", "-qm", "base")
    assert ri.dirty_inputs(tmp_path, IMAGE) == []
    (tmp_path / "src" / "app" / "b.py").write_text("y = 2\n", encoding="utf-8")
    assert ri.dirty_inputs(tmp_path, IMAGE) == ["src/app/b.py"]


def test_the_reference_to_sign_is_the_pinned_digest_behind_a_checked_prefix(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = ri.pinned_digest(ROOT, IMAGE)
    assert ri.sign_ref(ROOT, CONFIG, IMAGE, "127.0.0.1:63800/unpublished") == (
        f"127.0.0.1:63800/unpublished/papaia-assist@{pinned}"
    )
    monkeypatch.setenv("IMAGE_PUSH_PREFIX", "registry.test/x")
    assert ri.main(["sign-ref"]) == 0
    assert capsys.readouterr().out.strip() == f"registry.test/x/papaia-assist@{pinned}"
    monkeypatch.setenv("IMAGE_PUSH_PREFIX", "registry.test/`id`")
    assert ri.main(["sign-ref"]) == 2  # noqa: PLR2004
    refused = capsys.readouterr()
    assert refused.out == ""
    assert "registry prefix" in refused.err
    monkeypatch.delenv("IMAGE_PUSH_PREFIX")
    assert ri.main(["sign-ref"]) == 2  # noqa: PLR2004


def test_the_scan_list_names_the_images_not_built_here(tmp_path: Path) -> None:
    foreign = ri.foreign_refs(ROOT, CONFIG)
    assert foreign
    assert not [ref for ref in foreign if ri.split_ref(ref)[0] == OWN]
    # A delivery without any other image is a broken list, not an empty scan.
    _delivery(tmp_path, {"assist-api": SERVICE})
    with pytest.raises(ri.ImageError, match="no image"):
        ri.foreign_refs(tmp_path, _config())


def _archive(tmp_path: Path, extra: str | None = None) -> Path:
    blobs: dict[str, bytes] = {}

    def add(data: Any) -> str:
        raw = json.dumps(data).encode()
        digest = hashlib.sha256(raw).hexdigest()
        blobs[digest] = raw
        return f"sha256:{digest}"

    images = [
        {"digest": add({"arch": arch}), "platform": {"os": "linux", "architecture": arch}}
        for arch in ("amd64", "arm64")
    ]
    top = {"manifests": [{"digest": add({"manifests": images})}]}
    files = {f"blobs/sha256/{digest}": raw for digest, raw in blobs.items()}
    files |= {"index.json": json.dumps(top).encode(), "oci-layout": b"{}"}
    if extra:
        files[extra] = b"x"
    path = tmp_path / "image.oci.tar"
    with tarfile.open(path, "w") as tar:
        for name, raw in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
    return path


def test_the_archive_gives_one_layout_per_platform(tmp_path: Path) -> None:
    layouts = ri.unpack(_archive(tmp_path), tmp_path / "out", "papaia-assist")
    assert set(layouts) == {"amd64", "arm64"}
    for arch, layout in layouts.items():
        assert layout.name == f"papaia-assist.{arch}"
        (entry,) = json.loads((layout / "index.json").read_text())["manifests"]
        assert entry["platform"]["architecture"] == arch
        blob = layout / "blobs" / "sha256" / entry["digest"].removeprefix("sha256:")
        assert json.loads(blob.read_text()) == {"arch": arch}


@pytest.mark.parametrize("name", ["../escape", "blobs/sha256/../../x", "etc/passwd"])
def test_an_archive_with_other_entries_is_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(ri.ImageError, match="unexpected entry"):
        ri.unpack(_archive(tmp_path, extra=name), tmp_path / "out", "papaia-assist")


def test_pin_writes_the_digest_into_compose_and_example(tmp_path: Path) -> None:
    services = {"assist-api": SERVICE, "assist-core": {**SERVICE}}
    compose = _delivery(tmp_path, services)
    changed = ri.pin(tmp_path, _config().images[0], "0.1.0", OTHER)
    assert {path.name for path in changed} == {"docker-compose.yml", ".env.example"}
    assert compose.read_text(encoding="utf-8").count(f"{OWN}:0.1.0@{OTHER}") == 2  # noqa: PLR2004
    assert f"{OWN}:0.1.0@{OTHER}" in (compose.parent / ".env.example").read_text(encoding="utf-8")
    assert ri.compose_problems(tmp_path, compose, _config()) == []
    assert ri.pinned_digest(tmp_path, _config().images[0]) == OTHER
    with pytest.raises(ri.ImageError):
        ri.pin(tmp_path, _config().images[0], "0.1.0", "sha256:nope")


# --- the tree ------------------------------------------------------------------


def test_the_delivery_follows_the_image_rules() -> None:
    assert ri.check(ROOT) == []


def test_the_addon_compose_is_the_checked_delivery() -> None:
    # ASS-40-A3: the add-on the core installs pins the image by version and digest.
    names = {path.relative_to(ROOT).as_posix() for path in ri.delivery_files(ROOT)}
    assert names == {COMPOSE_REL}
    refs = ri.delivery_refs(ROOT)
    assert {ri.split_ref(ref)[0] for ref in refs} == {OWN, "docker.io/library/postgres"}
    assert all("@sha256:" in ref for ref in refs)


def test_the_release_version_is_one_version() -> None:
    # ASS-40-A3: the tag `vX.Y.Z` is the version of the project, the code and the
    # pinned image; any other tag is refused.
    version = ri.release_version(ROOT)
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert f'version = "{version}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    init = (ROOT / "src" / "app" / "__init__.py").read_text(encoding="utf-8")
    assert f'__version__ = "{version}"' in init
    # The tag check also refuses a pending exception entry (rule R2); the version
    # check alone is what this test holds.
    tagged = 1 if ri.release_problems(ROOT) else 0
    assert ri.main(["tag", f"v{version}"]) == tagged
    assert ri.main(["tag", f"v{version}.1"]) == 2  # noqa: PLR2004


def test_every_root_or_capability_deviation_has_a_reason() -> None:
    assert {(d.service, d.rule, d.capabilities) for d in CONFIG.deviations} == {
        ("assist-db", "root", ()),
        ("assist-db", "capabilities", ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID")),
        # Root without any capability, to write the clients' public keys (ASS-39-A1).
        ("assist-key-publish", "root", ()),
        # Hands the volumes of the journal's writers to the owner of the core's
        # configuration (ADR 0048).
        ("assist-writer-init", "root", ()),
        ("assist-writer-init", "capabilities", ("CHOWN",)),
        # Copies the core's audit client certificate of papaia-assist, whose key
        # belongs to root or to that owner, for assist-api (ADR 0051).
        ("assist-audit-init", "root", ()),
        ("assist-audit-init", "capabilities", ("CHOWN", "DAC_OVERRIDE")),
        # The writers of the journal and the key step of assist-api run as that owner.
        ("assist-api", "config-owner", ()),
        ("assist-migrate", "config-owner", ()),
        ("assist-api-key-init", "config-owner", ()),
    }
    assert all(len(d.reason) > 20 for d in CONFIG.deviations)  # noqa: PLR2004


def test_the_image_is_built_reproducibly_from_hashes() -> None:
    text = (ROOT / IMAGE.dockerfile).read_text(encoding="utf-8")
    assert "--require-hashes" in text
    # A slow package index is waited for and asked again (ASS-40-A1).
    step = next(a for w, a in ri._instructions(text) if w == "RUN" and "pip install" in a)
    assert re.search(r" --retries [0-9]+ ", step)
    assert re.search(r" --timeout [0-9]+ ", step)
    assert ri.dockerfile_problems(ROOT, IMAGE) == []
    # Byte code that does not depend on file times: the release build fixes them.
    assert "--no-compile" in text
    assert text.count("--invalidation-mode unchecked-hash") == 2  # noqa: PLR2004
    assert "ARG SOURCE_DATE_EPOCH" in text
    assert "--no-log-init" in text


def test_the_local_release_builder_takes_the_buildkit_of_the_workflow() -> None:
    # Another BuildKit writes another image history, so the pinned digest is
    # built locally with the BuildKit the workflow Images builds with.
    pinned = _variable("BUILDKIT_IMAGE")
    assert pinned == _workflow()["env"]["BUILDKIT_IMAGE"]
    assert ri.pin_problems(pinned) == []
    recipe = _recipe("release-builder")
    assert "--driver docker-container" in recipe
    assert '--driver-opt "image=$(BUILDKIT_IMAGE)"' in recipe
    assert "--platform linux/amd64,linux/arm64" in recipe
    assert "BuildKit version" in recipe


def _committed_exceptions() -> list[dict[str, Any]]:
    data = yaml.safe_load((ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    entries = data["vulnerabilities"]
    assert isinstance(entries, list)
    return entries


def test_the_exceptions_of_the_tree_load_and_hold_the_rules() -> None:
    data = yaml.safe_load((ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8"))
    today = datetime.datetime.now(tz=datetime.UTC).date()
    pinned = ri.foreign_refs(ROOT, CONFIG)
    assert ri.exception_problems(data, today, pinned=pinned) == []


def test_every_third_party_entry_is_scoped_to_a_pinned_digest_for_14_days() -> None:
    pinned = ri.foreign_refs(ROOT, CONFIG)
    for entry in _committed_exceptions():
        if "image" in entry:
            assert entry["image"] in pinned, entry["image"]
            assert ri.split_ref(entry["image"])[2] is not None, entry["id"]
            assert entry["expires"] - entry["added"] <= datetime.timedelta(days=14)
            assert entry["countersignature"] == "pending" or str(
                entry["countersignature"]
            ).startswith("signed ")
        else:
            # Own-image entries never name a third-party image or its packages.
            assert "postgres" not in str(entry), entry["id"]
            assert "pkg:deb/" not in str(entry.get("purls")), entry["id"]
            assert "gosu" not in str(entry.get("paths")), entry["id"]


def test_no_entry_covers_a_finding_without_a_fix() -> None:
    # libxml2 of postgres:18.7 has no fixed Debian package: the report lists it
    # (no-fix.txt), an exception entry for it is removed.
    ids = {entry["id"] for entry in _committed_exceptions()}
    assert "CVE-2026-6653" not in ids


# --- Makefile --------------------------------------------------------------------

CALLER = '--user "$$(id -u):$$(id -g)"'


def test_lint_runs_the_image_rule_and_the_tools_are_pinned() -> None:
    lint = re.search(r"^lint:(.*)$", _makefile(), re.M)
    assert lint is not None
    assert "check-images" in lint[1]
    for target in (
        "image-build",
        "image-pin",
        "image-sbom",
        "image-scan",
        "image-push",
        "image-sign",
        "image-verify",
        "image-verify-pin",
        "test-images",
    ):
        assert re.search(rf"^{target}:", _makefile(), re.M), target
    for tool in ("TRIVY_IMAGE", "COSIGN_IMAGE", "REGISTRY_IMAGE"):
        value = re.search(rf"^{tool} \?= (\S+)$", _makefile(), re.M)
        assert value is not None, tool
        assert ri.pin_problems(value[1]) == [], tool


def test_the_scan_covers_both_platforms_and_fails_closed() -> None:
    recipe = _recipe("image-scan")
    # The scanner writes the complete report (every severity, fixed and not
    # fixed); the gate decides (ASS-40-A5, PLT-36-A4, docs/images.md).
    report = _variable("TRIVY_REPORT")
    assert "--format json" in report
    for dropped in ("--severity", "--ignore-unfixed", "--ignorefile", "--exit-code"):
        assert dropped not in report, dropped
        assert dropped not in recipe, dropped
    assert "TRIVY_GATE" not in _makefile()
    assert recipe.count("$(TRIVY_REPORT)") == 2  # noqa: PLR2004
    assert "$(GATE)" in recipe
    assert "--scan own" in recipe
    assert "--scan foreign" in recipe
    # Reports of both platforms of every image go to one place, kept as an artifact.
    assert "$(SCAN_OUT)" in recipe
    assert _variable("SCAN_OUT").strip() == "$(IMAGE_OUT)/scan"
    # The list comes from the delivery and its failure stops the target.
    assert re.search(r"refs --foreign\)\" \|\| exit 1", recipe)
    assert re.search(r'test -n "\$\$refs" \|\|', recipe)
    assert re.search(r'image --platform "linux/\$\$arch" "\$\$ref"', recipe)
    assert recipe.count("for arch in amd64 arm64") == 2  # noqa: PLR2004
    assert "cyclonedx" in _recipe("image-sbom")


def test_the_gate_self_test_fails_a_gate_that_stopped_gating() -> None:
    recipe = _recipe("scan-gate-selftest")
    assert "fixable.json" in recipe
    assert "no-fix.json" in recipe
    # The seeded fixable report must give exactly exit 1, the other exit 0.
    assert re.search(r"-ne 1", recipe)
    for vid in ("CVE-2026-990001", "CVE-2026-990002"):
        assert vid in recipe
    assert _variable("GATE").strip() == "$(UV_RUN) python scripts/scan_gate.py"
    assert _variable("GATE_FIXTURES").strip() == "tests/data/scan"


def test_the_tools_run_as_the_calling_user_without_capabilities() -> None:
    for name in ("TRIVY", "COSIGN_RUN"):
        call = _variable(name)
        assert CALLER in call, name
        assert "--cap-drop ALL" in call, name
        assert "--security-opt no-new-privileges:true" in call, name
    for target in ("image-sbom", "image-scan"):
        assert "docker run" not in _recipe(target), target


def test_no_recipe_puts_the_registry_prefix_or_a_key_into_a_shell_line() -> None:
    recipes = "\n".join(line for line in _makefile().splitlines() if line.startswith("\t"))
    assert "$(IMAGE_PUSH_PREFIX)" not in recipes
    assert "$(COSIGN_PRIVATE_KEY)" not in recipes
    assert "$(COSIGN_PASSWORD)" not in recipes
    assert "$(IMAGES) push" in _recipe("image-push")
    assert "docker push" not in _makefile()
    for target in ("image-sign", "image-verify"):
        recipe = _recipe(target)
        # The reference comes checked from the script; a refused prefix stops the target.
        assert re.search(r'ref="\$\$\(\$\(IMAGES\) sign-ref\)" \|\| exit', recipe), target
        assert "papaia-assist@" not in recipe


def test_signing_reads_the_key_by_name_and_keeps_the_registry_out_of_the_public_log() -> None:
    sign = _recipe("image-sign")
    assert "--key env://COSIGN_PRIVATE_KEY" in sign
    assert sign.count("$(COSIGN_FLAGS)") == 2  # noqa: PLR2004
    assert "attest" in sign
    assert "cyclonedx" in sign
    flags = re.search(r"^COSIGN_FLAGS \?= (.*)$", _makefile(), re.M)
    assert flags is not None
    assert flags[1].strip() == "--tlog-upload=false"
    # The key reaches the signing calls only, never the verification.
    assert _variable("COSIGN_KEY") == "-e COSIGN_PRIVATE_KEY -e COSIGN_PASSWORD"
    assert sign.count("$(COSIGN_RUN) $(COSIGN_KEY) ") == 2  # noqa: PLR2004
    assert "COSIGN_PRIVATE_KEY" not in _variable("COSIGN_RUN")
    assert "$(COSIGN_KEY)" not in _recipe("image-verify")


def test_verification_checks_signature_and_list_with_the_public_key() -> None:
    verify = _recipe("image-verify")
    assert "cosign.pub:ro" in verify
    assert " verify " in verify
    assert "verify-attestation" in verify
    assert "--type cyclonedx" in verify
    assert verify.count("$(COSIGN_VERIFY_FLAGS)") == 2  # noqa: PLR2004
    flags = re.search(r"^COSIGN_VERIFY_FLAGS \?= (.*)$", _makefile(), re.M)
    assert flags is not None
    assert flags[1].strip() == "--insecure-ignore-tlog=true"


def test_the_default_test_run_starts_no_registry() -> None:
    assert "not registry" in _recipe("test")
    assert "-m registry" in _recipe("test-images")


# --- workflow and docs -----------------------------------------------------------


def test_the_workflow_builds_lists_and_scans_every_change_and_every_night() -> None:
    workflow = _workflow()
    assert {"pull_request", "push", "schedule"} <= _triggers(workflow)
    job = workflow["jobs"]["images"]
    runs = _runs(job)
    for target in ("make image-build", "make image-sbom", "make image-scan", "make vulns"):
        assert target in runs
    assert "COSIGN" not in json.dumps(job)
    assert "packages" not in json.dumps(job.get("permissions", {}))
    for each in workflow["jobs"].values():
        for step in each.get("steps", []):
            if "uses" in step:
                assert ACTION_SHA.match(step["uses"]), step["uses"]


def _step(job: dict[str, Any], text: str) -> tuple[int, dict[str, Any]]:
    found = [(i, s) for i, s in enumerate(job["steps"]) if text in str(s.get("run", s.get("uses")))]
    assert len(found) == 1, text
    return found[0]


def test_every_change_runs_the_gate_self_test_before_the_scan() -> None:
    job = _workflow()["jobs"]["images"]
    selftest, step = _step(job, "make scan-gate-selftest")
    assert "if" not in step
    assert selftest < _step(job, "make image-scan")[0]


def test_the_scan_reports_are_kept_for_90_days_even_when_the_scan_fails() -> None:
    job = _workflow()["jobs"]["images"]
    index, upload = _step(job, "actions/upload-artifact@")
    assert "!cancelled()" in upload["if"]
    assert "always()" not in upload["if"]
    assert upload["with"]["name"] == "image-scan-reports"
    paths = str(upload["with"]["path"]).split()
    assert "dist/images/scan/" in paths
    # The listed lines of the dependency gate go into the same artifact.
    assert "dist/vulns/vuln-gate.txt" in paths
    assert upload["with"]["retention-days"] == 90  # noqa: PLR2004
    assert upload["with"]["if-no-files-found"] == "error"
    assert _step(job, "make image-scan")[0] < index
    assert _step(job, "make vulns")[0] < index


def test_a_push_to_a_release_branch_fails_on_a_stale_pin() -> None:
    job = _workflow()["jobs"]["images"]
    build, _ = _step(job, "make image-build")
    index, verify = _step(job, "make image-verify-pin")
    assert index > build
    condition = " ".join(str(verify["if"]).split())
    assert "github.event_name == 'push'" in condition
    assert "startsWith(github.ref, 'refs/heads/releases/')" in condition
    # The builder is removed whatever the verification gives.
    remove, cleanup = _step(job, "docker buildx rm")
    assert cleanup["if"] == "always()"
    assert remove > index


def test_the_image_build_keeps_its_dependencies_in_a_cache_keyed_by_the_lock_file() -> None:
    workflow = _workflow()
    job = workflow["jobs"]["images"]
    index, cache = _step(job, "actions/cache@")
    build, step = _step(job, "make image-build")
    assert index < build
    key = cache["with"]["key"]
    assert "hashFiles(" in key
    assert "docker/assist/requirements.txt" in key
    assert "docker/assist/Dockerfile" in key
    folder = cache["with"]["path"]
    assert folder.startswith("${{ runner.temp }}/")
    assert f"--cache {folder}" in " ".join(str(step["run"]).split()) or (
        "--cache ${IMAGE_CACHE}" in str(step["run"]) and step["env"]["IMAGE_CACHE"] == folder
    )
    # The release builds from the package index, never from a cache.
    release = json.dumps(workflow["jobs"]["release"])
    assert "actions/cache" not in release
    assert "--cache" not in release


def test_only_a_version_tag_on_the_default_branch_pushes_and_signs() -> None:
    # ASS-40-A3: the image of a version tag is pushed to the registry, signed and
    # verified, so a host without local images can pull it.
    release = _workflow()["jobs"]["release"]
    assert release["if"] == "startsWith(github.ref, 'refs/tags/v')"
    assert "images" in release["needs"]
    assert release["environment"] == "release"
    assert release["permissions"] == {"contents": "read", "packages": "write"}
    steps = release["steps"]
    assert steps[0]["with"]["fetch-depth"] == 0
    runs = [str(step.get("run", "")) for step in steps]
    guard = next(i for i, run in enumerate(runs) if "merge-base --is-ancestor" in run)
    later = [i for i, run in enumerate(runs) if "docker login" in run or "make image-" in run]
    assert later
    assert guard < min(later)
    joined = "\n".join(runs)
    assert "release_images.py tag" in joined
    assert joined.count("make image-push") == 1
    assert joined.index("image-scan") < joined.index("make image-push")
    assert joined.index("make image-push") < joined.index("make image-sign")
    text = WORKFLOW.read_text(encoding="utf-8")
    assert not re.search(r"COSIGN_(PRIVATE_KEY|PASSWORD):\s*[^$\s]", text)


def test_the_docs_name_the_rules_the_settings_and_the_open_decision() -> None:
    docs = DOCS.read_text(encoding="utf-8")
    for text in (
        "make check-images",
        "environment `release`",
        "`v*`",
        "--tlog-upload=false",
        "--insecure-ignore-tlog",
        "Open decision",
        "make image-verify",
        "make image-verify-pin",
        "dependency cache",
    ):
        assert text in docs, text
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    for text in ("releases/", "make image-verify-pin", "make image-build image-pin"):
        assert text in contributing, text


def test_the_docs_state_the_gate_rule_the_report_and_the_monthly_review() -> None:
    docs = DOCS.read_text(encoding="utf-8")
    for text in (
        "## Findings",
        "no-fix.txt",
        "image-scan-reports",
        "step summary",
        "14 days",
        "### Monthly review",
        "| Date | Run | Counts per image | Actions |",
        "countersignature",
        "first working day",
    ):
        assert text in docs, text
    header = (ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8").split("vulnerabilities:")[0]
    assert "docs/images.md" in header
    assert "Monthly review" in header


# --- accepted findings -------------------------------------------------------------

EXCEPTION = {
    "id": "CVE-2026-0001",
    "purls": ["pkg:deb/debian/example"],
    "statement": "no fixed package yet; the code is not reached",
    "expired_at": datetime.date(2026, 12, 31),
}
TODAY = datetime.date(2026, 11, 21)


def test_a_scoped_dated_exception_passes() -> None:
    assert ri.exception_problems({"vulnerabilities": [EXCEPTION]}, TODAY) == []
    by_path = {k: v for k, v in EXCEPTION.items() if k != "purls"} | {"paths": ["usr/bin/x"]}
    assert ri.exception_problems({"vulnerabilities": [by_path]}, TODAY) == []
    as_text = EXCEPTION | {"expired_at": "2026-12-31"}
    assert ri.exception_problems({"vulnerabilities": [as_text]}, TODAY) == []


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"purls": None}, "paths or purls"),
        ({"purls": []}, "paths or purls"),
        ({"purls": "pkg:deb/debian/example"}, "paths or purls"),
        ({"expired_at": datetime.date(2027, 2, 20)}, "90 days"),
        ({"expired_at": "2026-13-45"}, "date"),
        ({"expired_at": None}, "date"),
        ({"statement": "short"}, "statement"),
        ({"id": "anything"}, "id"),
        ({"note": "x"}, "unknown"),
    ],
)
def test_a_broken_exception_is_reported(change: dict[str, Any], word: str) -> None:
    entry = {k: v for k, v in (EXCEPTION | change).items() if v is not None}
    found = "\n".join(ri.exception_problems({"vulnerabilities": [entry]}, TODAY))
    assert word in found


PG = f"docker.io/library/postgres:18.7@{DIGEST}"
THIRD_PARTY = {
    "id": "CVE-2026-0001",
    "image": PG,
    "package": "libexample1",
    "statement": "Debian fix available, upstream image not rebuilt yet",
    "added": datetime.date(2026, 11, 20),
    "expires": datetime.date(2026, 12, 4),
    "countersignature": "pending",
}


def test_a_third_party_entry_of_14_days_for_a_pinned_digest_passes() -> None:
    data = {"vulnerabilities": [THIRD_PARTY, EXCEPTION]}
    assert ri.exception_problems(data, TODAY, pinned=[PG]) == []
    signed = THIRD_PARTY | {"countersignature": "signed 2026-11-21"}
    assert ri.exception_problems({"vulnerabilities": [signed]}, TODAY, pinned=[PG]) == []
    untagged = THIRD_PARTY | {"image": f"docker.io/library/postgres@{DIGEST}"}
    assert ri.exception_problems({"vulnerabilities": [untagged]}, TODAY, pinned=[PG]) == []


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"expires": datetime.date(2026, 12, 5)}, "14 days"),
        ({"expires": datetime.date(2026, 11, 20)}, "after"),
        ({"expires": "2026-12-4"}, "date"),
        ({"added": datetime.date(2026, 11, 22)}, "future"),
        ({"added": None}, "added"),
        ({"image": "docker.io/library/postgres:18.7"}, "digest"),
        ({"image": f"docker.io/library/postgres:18.7@{OTHER}"}, "not pinned"),
        ({"image": f"docker.io/library/postgres:18.6@{DIGEST}"}, "not pinned"),
        ({"package": None}, "package"),
        ({"package": "a b"}, "package"),
        ({"countersignature": None}, "countersignature"),
        ({"countersignature": "yes"}, "countersignature"),
        ({"countersignature": "signed 2026-11-19"}, "countersignature"),
        ({"countersignature": "signed 2026-11-22"}, "countersignature"),
        ({"statement": "short"}, "statement"),
        ({"purls": ["pkg:deb/debian/libexample1"]}, "unknown"),
        ({"expired_at": datetime.date(2026, 12, 4)}, "unknown"),
    ],
)
def test_a_wider_third_party_entry_is_refused(change: dict[str, Any], word: str) -> None:
    entry = {k: v for k, v in (THIRD_PARTY | change).items() if v is not None}
    found = "\n".join(ri.exception_problems({"vulnerabilities": [entry]}, TODAY, pinned=[PG]))
    assert word in found


def test_an_expired_third_party_entry_is_refused() -> None:
    data = {"vulnerabilities": [THIRD_PARTY]}
    assert ri.exception_problems(data, datetime.date(2026, 12, 4), pinned=[PG]) == []
    found = ri.exception_problems(data, datetime.date(2026, 12, 5), pinned=[PG])
    assert "expired" in "\n".join(found)


def test_a_third_party_entry_listed_twice_is_refused() -> None:
    data = {"vulnerabilities": [THIRD_PARTY, THIRD_PARTY]}
    assert "twice" in "\n".join(ri.exception_problems(data, TODAY, pinned=[PG]))


def test_check_images_holds_the_third_party_entries_to_the_pinned_digests() -> None:
    # make check-images reads the pinned references of the delivery itself.
    pinned = ri.foreign_refs(ROOT, CONFIG)
    entry = THIRD_PARTY | {"image": f"docker.io/library/postgres:18.7@{OTHER}"}
    assert pinned
    assert "not pinned" in "\n".join(
        ri.exception_problems({"vulnerabilities": [entry]}, TODAY, pinned=pinned)
    )


def test_other_shapes_of_the_exception_file_are_refused() -> None:
    assert ri.exception_problems({"misconfigurations": []}, TODAY)
    assert ri.exception_problems({"vulnerabilities": ["CVE-2026-0001"]}, TODAY)
    assert ri.exception_problems(["CVE-2026-0001"], TODAY)


# --- pinned database image, release without pending entries, upstream tag ---------

# The PostgreSQL image the delivery pins: the rebuild of postgres:18.7 on Debian
# 13.8 (Kerberos and zlib fixed upstream), at the digest the tag names since
# 2026-11-29 (linux/amd64 and linux/arm64 unchanged, linux/riscv64 rebuilt). A
# re-pin changes this constant.
POSTGRES_TAG = "docker.io/library/postgres:18.7"
POSTGRES_DIGEST = "sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328"
POSTGRES = f"{POSTGRES_TAG}@{POSTGRES_DIGEST}"
# The digest pinned before the tag moved: no entry may name it any more.
POSTGRES_OLD = "sha256:c699303802144847d238196173655dbbecf7a96aeca1565f2b02eb671a1f0b6b"
# The renewal of 2026-12-07 of the entries of 2026-11-29 (ending 2026-12-13): added on
# the day of the check, 14 days at most, pending until the security officer signs.
POSTGRES_ENTRY_ADDED = datetime.date(2026, 12, 7)
# The last day of a third-party entry for this digest; a re-pin never extends it.
POSTGRES_ENTRY_END = datetime.date(2026, 12, 21)
# DSA-6682-1 (CVE-2026-107494, CVE-2026-124709) for the same digest: a new
# submission of 2026-12-04, renewed with the others on 2026-12-07.
OPENSSL_PACKAGES = {"libssl3t64", "openssl", "openssl-provider-legacy"}
OPENSSL_IDS = {"CVE-2026-107494", "CVE-2026-124709"}
OPENSSL_ENTRY_ADDED = datetime.date(2026, 12, 7)
OPENSSL_ENTRY_END = datetime.date(2026, 12, 21)
# CVE-2026-136270 (glibc) for the same digest: a submission of 2026-12-15.
GLIBC_PACKAGES = {"libc-bin", "libc-l10n", "libc6", "locales"}
GLIBC_ENTRY_ADDED = datetime.date(2026, 12, 15)
GLIBC_ENTRY_END = datetime.date(2026, 12, 29)
REGISTRY_DATA = ROOT / "tests" / "data" / "registry"


def test_the_delivery_pins_the_rebuilt_postgres_image() -> None:
    compose = yaml.safe_load((ROOT / COMPOSE_REL).read_text(encoding="utf-8"))
    image = compose["services"]["assist-db"]["image"]
    assert image == f"${{PAPAIA_ASSIST_POSTGRES_IMAGE:-{POSTGRES}}}"
    example = (ROOT / "deploy" / "papaia-addon" / ".env.example").read_text(encoding="utf-8")
    assert f"\nPAPAIA_ASSIST_POSTGRES_IMAGE={POSTGRES}\n" in example
    assert POSTGRES in ri.foreign_refs(ROOT, CONFIG)
    for path in (ROOT / COMPOSE_REL, ROOT / "deploy" / "papaia-addon" / ".env.example"):
        assert POSTGRES_OLD.removeprefix("sha256:") not in path.read_text(encoding="utf-8")


def test_the_development_compose_file_is_not_part_of_the_delivery() -> None:
    # docker/assist/compose.yaml serves the development stack only; the
    # delivery is the add-on folder.
    delivered = {path.relative_to(ROOT).as_posix() for path in ri.delivery_files(ROOT)}
    assert "docker/assist/compose.yaml" not in delivered
    assert COMPOSE_REL in delivered


def _third_party_entries() -> list[dict[str, Any]]:
    return [entry for entry in _committed_exceptions() if "image" in entry]


def test_the_postgres_entries_are_the_renewal_for_the_pinned_digest() -> None:
    others = OPENSSL_PACKAGES | GLIBC_PACKAGES
    entries = [e for e in _third_party_entries() if e["package"] not in others]
    assert entries
    packages: dict[str, set[str]] = {}
    for entry in entries:
        where = f"{entry['id']} {entry['package']}"
        assert entry["image"] == POSTGRES, where
        assert entry["package"] in {"libzstd1", "zstd", "stdlib"}, where
        packages.setdefault(entry["package"], set()).add(entry["id"])
        assert entry["added"] == POSTGRES_ENTRY_ADDED, where
        assert entry["expires"] <= POSTGRES_ENTRY_END, where
        signature = str(entry["countersignature"])
        signed = re.fullmatch(r"signed (\d{4}-\d{2}-\d{2})", signature)
        assert signature == "pending" or signed, where
        if signed:
            assert datetime.date.fromisoformat(signed[1]) >= POSTGRES_ENTRY_ADDED, where
        statement = " ".join(str(entry["statement"]).split())
        # Rule R1: the checked tag, its current digest and the day of the check.
        assert "postgres:18.7" in statement, where
        assert POSTGRES_DIGEST in statement, where
        assert f"checked {POSTGRES_ENTRY_ADDED}" in statement, where
        assert "linux/amd64" in statement, where
        assert "linux/arm64" in statement, where
        assert "Renewal of the entry of 2026-11-29" in statement, where
        if entry["package"] == "stdlib":
            assert "gosu" in statement, where
            assert "go1.24.6" in statement, where
        else:
            assert "1.5.7+dfsg-1" in statement, where
    assert packages["libzstd1"] == packages["zstd"] == {"CVE-2026-124851"}
    assert "CVE-2025-68121" in packages["stdlib"]


def test_the_openssl_entries_hold_the_renewal_of_2026_12_07() -> None:
    entries = [e for e in _third_party_entries() if e["package"] in OPENSSL_PACKAGES]
    found = sorted((e["id"], e["package"]) for e in entries)
    assert found == sorted((i, p) for i in OPENSSL_IDS for p in OPENSSL_PACKAGES)
    for entry in entries:
        where = f"{entry['id']} {entry['package']}"
        assert entry["image"] == POSTGRES, where
        assert entry["added"] == OPENSSL_ENTRY_ADDED, where
        assert entry["expires"] <= OPENSSL_ENTRY_END, where
        signature = str(entry["countersignature"])
        signed = re.fullmatch(r"signed (\d{4}-\d{2}-\d{2})", signature)
        assert signature == "pending" or signed, where
        if signed:
            assert datetime.date.fromisoformat(signed[1]) >= OPENSSL_ENTRY_ADDED, where
        statement = " ".join(str(entry["statement"]).split())
        # Rule R1: the checked tag, its current digest and the day of the check.
        assert "postgres:18.7" in statement, where
        assert POSTGRES_DIGEST in statement, where
        assert f"checked {OPENSSL_ENTRY_ADDED}" in statement, where
        assert "linux/amd64" in statement, where
        assert "linux/arm64" in statement, where
        assert "3.5.9-1~deb13u1" in statement, where
        assert "3.5.10-1~deb13u1" in statement, where
        assert "DSA-6682-1" in statement, where


def test_the_glibc_entries_hold_the_submission_of_2026_12_15() -> None:
    entries = [e for e in _third_party_entries() if e["package"] in GLIBC_PACKAGES]
    assert sorted((e["id"], e["package"]) for e in entries) == sorted(
        ("CVE-2026-136270", package) for package in GLIBC_PACKAGES
    )
    for entry in entries:
        where = f"{entry['id']} {entry['package']}"
        assert entry["image"] == POSTGRES, where
        assert entry["added"] == GLIBC_ENTRY_ADDED, where
        assert entry["expires"] <= GLIBC_ENTRY_END, where
        signature = str(entry["countersignature"])
        signed = re.fullmatch(r"signed (\d{4}-\d{2}-\d{2})", signature)
        assert signature == "pending" or signed, where
        if signed:
            assert datetime.date.fromisoformat(signed[1]) >= GLIBC_ENTRY_ADDED, where
        statement = " ".join(str(entry["statement"]).split())
        assert "postgres:18.7" in statement, where
        assert POSTGRES_DIGEST in statement, where
        assert f"checked {GLIBC_ENTRY_ADDED}" in statement, where
        assert "linux/amd64" in statement, where
        assert "linux/arm64" in statement, where


def test_a_pending_renewal_stops_the_release_until_it_is_signed() -> None:
    # Rule R2: the release check names every entry the security officer has not signed.
    refused = "\n".join(ri.release_problems(ROOT))
    for entry in _third_party_entries():
        named = f"{entry['id']} {entry['package']} {entry['image']}:" in refused
        assert named == (entry["countersignature"] == "pending"), entry["id"]


def test_no_entry_names_the_digest_pinned_before_the_rebuild() -> None:
    text = (ROOT / ri.EXCEPTIONS_PATH).read_text(encoding="utf-8")
    assert POSTGRES_OLD.removeprefix("sha256:") not in text


PENDING = {
    "id": "CVE-2026-0002",
    "image": POSTGRES,
    "package": "libexample1",
    "statement": "Debian fix available, upstream image not rebuilt yet",
    "added": datetime.date(2026, 11, 20),
    "expires": datetime.date(2026, 12, 4),
    "countersignature": "pending",
}


def test_a_pending_entry_stops_the_release_and_is_named() -> None:
    signed = PENDING | {"id": "CVE-2026-0003", "countersignature": "signed 2026-11-21"}
    unsigned = {k: v for k, v in PENDING.items() if k != "countersignature"}
    unsigned["id"] = "CVE-2026-0004"
    data = {"vulnerabilities": [EXCEPTION, signed, PENDING, unsigned]}
    found = ri.unsigned_entries(data)
    assert len(found) == 2  # noqa: PLR2004
    assert "CVE-2026-0002" in found[0]
    assert "libexample1" in found[0]
    assert POSTGRES in found[0]
    assert "CVE-2026-0004" in found[1]
    assert ri.unsigned_entries({"vulnerabilities": [EXCEPTION, signed]}) == []
    assert ri.unsigned_entries(None) == []


def test_the_milestone_gate_still_accepts_a_pending_entry() -> None:
    assert ri.exception_problems({"vulnerabilities": [PENDING]}, TODAY, pinned=[POSTGRES]) == []


def _tree_with(tmp_path: Path, data: dict[str, Any]) -> Path:
    for rel in (
        ri.MANIFEST_PATH,
        "pyproject.toml",
        "src/app/__init__.py",
        *[path.relative_to(ROOT).as_posix() for path in ri.delivery_files(ROOT)],
        "deploy/papaia-addon/.env.example",
        "docker/images.toml",
    ):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / rel).read_bytes())
    exceptions = tmp_path / ri.EXCEPTIONS_PATH
    exceptions.parent.mkdir(parents=True, exist_ok=True)
    exceptions.write_text(yaml.safe_dump(data), encoding="utf-8")
    return tmp_path


def test_the_tag_and_the_release_check_refuse_a_pending_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    version = ri.release_version(ROOT)
    root = _tree_with(tmp_path, {"vulnerabilities": [PENDING]})
    for argv in (["tag", f"v{version}"], ["release-check"]):
        assert ri.main(argv, root=root) == 1
        err = capsys.readouterr().err
        assert "CVE-2026-0002" in err
        assert "libexample1" in err
        assert POSTGRES in err
    signed = PENDING | {"countersignature": "signed 2026-11-21"}
    root = _tree_with(tmp_path, {"vulnerabilities": [signed]})
    assert ri.main(["tag", f"v{version}"], root=root) == 0
    assert ri.main(["release-check"], root=root) == 0
    # The tree as committed may be released once every entry is signed (rule R2).
    assert ri.main(["release-check"]) == (1 if ri.release_problems(ROOT) else 0)


def test_the_release_job_and_the_local_release_refuse_pending_entries() -> None:
    release = _workflow()["jobs"]["release"]
    runs = [str(step.get("run", "")) for step in release["steps"]]
    tag = next(i for i, run in enumerate(runs) if "release_images.py tag" in run)
    later = [i for i, run in enumerate(runs) if "make image-" in run or "docker login" in run]
    assert tag < min(later)
    # The local release path: nothing is pushed while an entry is unsigned.
    assert re.search(r"^image-push: release-check\b", _makefile(), re.M)
    assert "release_images.py release-check" in _makefile() or "$(IMAGES) release-check" in (
        _recipe("release-check")
    )
    # The scan of every change keeps accepting pending entries (milestone branches).
    assert "release-check" not in _runs(_workflow()["jobs"]["images"])
    assert "release-check" not in _recipe("image-scan")


def _recorded_index(name: str) -> bytes:
    return (REGISTRY_DATA / name).read_bytes()


def test_the_recorded_index_is_the_pinned_digest() -> None:
    raw = _recorded_index("postgres-18.7.index.json")
    assert f"sha256:{hashlib.sha256(raw).hexdigest()}" == POSTGRES_DIGEST


def test_an_unchanged_upstream_tag_passes_and_a_moved_one_fails() -> None:
    raw = _recorded_index("postgres-18.7.index.json")
    asked: list[str] = []

    def fetch(ref: str) -> bytes:
        asked.append(ref)
        return raw

    assert ri.upstream_moves([POSTGRES], fetch) == []
    assert asked == [POSTGRES_TAG]
    old = f"{POSTGRES_TAG}@{POSTGRES_OLD}"
    found = ri.upstream_moves([old], fetch)
    assert len(found) == 1
    assert POSTGRES_TAG in found[0]
    assert POSTGRES_OLD in found[0]
    assert POSTGRES_DIGEST in found[0]
    assert "3 working days" in found[0]


def test_the_upstream_check_reads_only_images_with_an_entry() -> None:
    refs = ri.exception_refs(ROOT, CONFIG)
    assert refs == [POSTGRES]
    data = {"vulnerabilities": [EXCEPTION]}
    assert ri.exception_refs(ROOT, CONFIG, data=data) == []


@pytest.mark.parametrize(
    "ref",
    ["docker.io/library/postgres", f"docker.io/library/postgres@{DIGEST}", "postgres:18.7"],
)
def test_an_upstream_reference_without_tag_or_digest_is_refused(ref: str) -> None:
    with pytest.raises(ri.ImageError):
        ri.upstream_moves([ref], lambda _: b"{}")


def test_the_registry_request_is_anonymous_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = _recorded_index("postgres-18.7.index.json")
    index_url = "https://registry-1.docker.io/v2/library/postgres/manifests/18.7"
    index_type = "application/vnd.oci.image.index.v1+json"
    calls: list[tuple[str, dict[str, str]]] = []

    class _Response(io.BytesIO):
        def __init__(self, body: bytes, headers: dict[str, str]) -> None:
            super().__init__(body)
            self.headers = headers

        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    served = {"digest": POSTGRES_DIGEST}

    def urlopen(request: Any, timeout: float) -> _Response:
        headers = {k.lower(): v for k, v in request.header_items()}
        calls.append((request.full_url, headers))
        assert timeout <= 60  # noqa: PLR2004
        if request.full_url.startswith("https://auth.docker.io/"):
            return _Response(json.dumps({"token": "anonymous-pull"}).encode(), {})
        assert request.full_url == index_url
        if "authorization" not in headers:
            challenge = (
                'Bearer realm="https://auth.docker.io/token",service="registry.docker.io",'
                'scope="repository:library/postgres:pull"'
            )
            denied = email.message.Message()
            denied["WWW-Authenticate"] = challenge
            raise urllib.error.HTTPError(index_url, 401, "Unauthorized", denied, None)
        return _Response(
            raw, {"Content-Type": index_type, "Docker-Content-Digest": served["digest"]}
        )

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert ri.registry_index(POSTGRES_TAG) == raw
    assert [url.split("?")[0] for url, _ in calls] == [
        index_url,
        "https://auth.docker.io/token",
        index_url,
    ]
    token_url, token_headers = calls[1]
    assert "repository%3Alibrary%2Fpostgres%3Apull" in token_url
    assert "service=registry.docker.io" in token_url
    assert "authorization" not in token_headers
    assert calls[2][1]["authorization"] == "Bearer anonymous-pull"
    assert index_type in calls[2][1]["accept"]
    # Bytes that do not hash to the digest the registry names are refused.
    served["digest"] = POSTGRES_OLD
    with pytest.raises(ri.ImageError, match="does not match"):
        ri.registry_index(POSTGRES_TAG)
    # Only a tag of a fully named image is resolved.
    with pytest.raises(ri.ImageError):
        ri.registry_index(POSTGRES)
    with pytest.raises(ri.ImageError):
        ri.registry_index("postgres:18.7")


def test_the_weekly_run_checks_the_upstream_tags_without_credentials() -> None:
    workflow = _workflow()
    on = workflow["on"] if "on" in workflow else workflow[True]  # type: ignore[index]
    crons = [entry["cron"] for entry in on["schedule"]]
    weekly = [cron for cron in crons if cron.split()[4] != "*"]
    assert len(weekly) == 1
    job = workflow["jobs"]["upstream"]
    assert weekly[0] in str(job["if"])
    assert "make upstream-digests" in _runs(job)
    text = json.dumps(job)
    assert "secrets." not in text
    assert "docker login" not in text
    assert job.get("permissions", {"contents": "read"}) == {"contents": "read"}
    # The weekly run is the tag check only, not a second build.
    assert weekly[0] in str(workflow["jobs"]["images"]["if"])
    assert "upstream-digests" in _recipe("upstream-digests") or "upstream" in _recipe(
        "upstream-digests"
    )


def test_the_docs_state_the_re_pin_rule_and_the_release_check() -> None:
    docs = " ".join(DOCS.read_text(encoding="utf-8").split())
    for text in (
        "make upstream-digests",
        "3 working days",
        "make release-check",
        "pending",
        POSTGRES_DIGEST,
    ):
        assert text in docs, text
