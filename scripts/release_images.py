"""Image rules of the add-on and the release build (ASS-40, PLT-36, PLT-37).

``check``     holds the compose file of the add-on and the Dockerfile to the
              rules: each image is named ``name:version@sha256:digest`` (never
              ``latest``, ``dev`` or a branch), the example environment names
              the same pins, the manifest the same versions, nothing is built
              at install time, and every container runs read only, without
              capabilities and as a numeric user other than 0. A service that
              needs root or a capability, or runs as the account that owns the
              core's configuration (``${UID:-1000}:${GID:-1000}``), is listed
              with its reason in ``docker/images.toml``.
``build``     builds the image for both platforms from the declared inputs, with
              fixed times and without attestations inside the index, so the
              same tree gives the same digest; into an OCI archive with one
              layout per platform for the scanner. A failed build is tried
              again (``--attempts``); ``--cache`` reads and renews a local
              layer cache, so the dependencies need the package index only
              when the lock file changed.
``packages``  lists the Debian packages the Dockerfile's apt step pins, as
              the package database of each built platform holds them, and
              fails when one is missing or older than the pinned version.
``verify-pin`` compares the digest of the last build with the pin: a stale pin
              fails (pushes to ``releases/*``).
``push``      builds the archive again, and only when it gives the pinned digest
              issues the build that names the registry (``IMAGE_PUSH_PREFIX``).
``pin``       writes a built digest into the compose file and ``.env.example``.
``sign-ref``  prints ``prefix/name@digest`` of the pinned image: the one
              reference that is signed and verified.
``release-check`` refuses a release while an entry of
              ``security/exceptions.yaml`` is not countersigned (``pending``
              or none); ``tag`` runs it after the version check.
``upstream``  resolves the tag of every pinned third-party image that has an
              exception entry in its registry (anonymous pull token, index
              only) and fails when the tag points to another digest than the
              pin: the image is then re-pinned within 3 working days.
``refs``, ``pinned``, ``built``, ``version`` and ``tag`` print or check what
the release steps need.

``check`` also holds ``security/exceptions.yaml`` to its rules; the decision on
the scan reports is ``scan_gate.py``.

Standard library and PyYAML only.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = "docker/images.toml"
DELIVERY_GLOB = "deploy/papaia-addon/**/docker-compose*.yml"
MANIFEST_PATH = "deploy/papaia-addon/papaia-app.yaml"
EXCEPTIONS_PATH = "security/exceptions.yaml"
EXCEPTION_DAYS = 90
# A fixable finding of a third-party image whose distribution ships the fix but
# whose upstream image is not rebuilt yet: one digest, one package, 14 days.
THIRD_PARTY_DAYS = 14
_OWN_FIELDS = {"id", "paths", "purls", "statement", "expired_at"}
_THIRD_PARTY_FIELDS = {
    "id",
    "image",
    "package",
    "statement",
    "added",
    "expires",
    "countersignature",
}
# The registry prefix of a release reaches the script through the environment,
# never through a shell line.
PREFIX_VARIABLE = "IMAGE_PUSH_PREFIX"
MOVING = {"latest", "dev", "main", "master", "edge", "nightly", "stable", "head", "snapshot"}
RULES = ("root", "capabilities", "config-owner")
# The account that owns the core's configuration (UID and GID of the core's .env).
# A writer service of the erasure journal runs as it, since the core hands it the
# journal file of that account (ADR 0048); only as a listed deviation.
CONFIG_OWNER = "${UID:-1000}:${GID:-1000}"
# Namespaces of the host a delivery never joins, and host directories it never
# mounts: the root and the directories that hold the runtime socket.
HOST_NAMESPACES = ("network_mode", "pid", "ipc", "userns_mode", "uts", "cgroup")
HOST_DIRECTORIES = ("/", "/var", "/run", "/var/run")
_SOCKET_PARENTS = ("/run/", "/var/run/")
_VARIABLE_DEFAULT = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*:?-([^}]*)\}")
_UNCONFINED = re.compile(r"^(seccomp|apparmor|systempaths)[:=]unconfined$")
_LABEL_OFF = re.compile(r"^label[:=]disable$")
_CAPABILITY = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")
_USER = re.compile(r"^[0-9]{1,10}(?::[0-9]{1,10})?$")
_EXCEPTION_ID = re.compile(r"^(CVE|GHSA|DSA|DLA|TEMP)-[A-Za-z0-9-]+$")
_PACKAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._~-]{0,99}$")
_SIGNED = re.compile(r"^signed (\d{4}-\d{2}-\d{2})$")
_NAME = re.compile(
    r"^[a-z0-9]+(?:[._-][a-z0-9]+)*(?::[0-9]{1,5})?(?:/[a-z0-9]+(?:[._-]+[a-z0-9]+)*)*$"
)
_TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_VERSION_TAG = re.compile(r"^v?[0-9]+\.[0-9]+(?:\.[0-9]+){0,2}(?:[.-][0-9A-Za-z]+)*$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_VARIABLE = re.compile(r"^\$\{(?P<var>[A-Z][A-Z0-9_]*)(?::-(?P<default>[^}\s]*))?[^}]*\}$")
_PREFIX = re.compile(
    r"^[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]{1,5})?(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*$"
)
_SEMVER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
# A cache folder becomes part of a buildx option list: plain path segments only.
_CACHE_PART = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")
_MAX_CACHE = 200
# The only places a build fetches from: the dependency step and the package
# index, and the one apt step and the Debian security archive.
PACKAGE_INDEX = "https://pypi.org/simple"
# The apt step takes fixed versions of Debian packages the pinned base still
# lacks: exact versions, from the security archive only, checked with the
# archive keyring of the base, upgrades only; the lists and logs leave the
# image, so the step adds nothing that changes from build to build.
SECURITY_ARCHIVE = "http://deb.debian.org/debian-security"
ARCHIVE_KEYRING = "/usr/share/keyrings/debian-archive-keyring.pgp"
# A file of the build container, removed in the same step; never on the host.
_SECURITY_LIST = "/tmp/debian-security.sources"  # noqa: S108
_APT_SOURCES = f"-o Dir::Etc::SourceList={_SECURITY_LIST} -o Dir::Etc::SourceParts=/dev/null"
_DEB_NAME = r"[a-z0-9][a-z0-9+.-]+"
_DEB_VERSION = r"(?:[0-9]+:)?[0-9][A-Za-z0-9.+~-]*"
_APT_STEP = re.compile(
    re.escape(f"printf '%s\\n' 'Types: deb' 'URIs: {SECURITY_ARCHIVE}' 'Suites: ")
    + r"[a-z]+-security"
    + re.escape(
        f"' 'Components: main' 'Signed-By: {ARCHIVE_KEYRING}' > {_SECURITY_LIST}"
        f" && apt-get update {_APT_SOURCES}"
        f" && apt-get install --yes --no-install-recommends --only-upgrade {_APT_SOURCES} "
    )
    + rf"(?P<packages>(?:{_DEB_NAME}={_DEB_VERSION} )+)"
    + re.escape(
        f"&& rm -rf {_SECURITY_LIST} /var/lib/apt/lists/* /var/log/apt/* /var/log/dpkg.log"
        " /var/cache/ldconfig/aux-cache"
    )
)
_DEB_VERSION_FULL = re.compile(rf"^{_DEB_VERSION}$")
_MAX_DEB_VERSION = 200
DPKG_STATUS = "var/lib/dpkg/status"
_MAX_STATUS = 64 * 1024 * 1024
# A build that fails (a package index that does not answer) is tried again.
BUILD_ATTEMPTS = 3
MAX_ATTEMPTS = 5
RETRY_PAUSES = (20, 60, 120, 180)
# The weekly tag check reads the registry index only, with an anonymous pull
# token; nothing is signed in and nothing is pulled.
REGISTRY_HOSTS = {"docker.io": "registry-1.docker.io"}
INDEX_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
REGISTRY_TIMEOUT = 30
_MAX_INDEX = 4 * 1024 * 1024
_MAX_TOKEN_ANSWER = 64 * 1024
_CHALLENGE = re.compile(r'(\w+)="([^"]*)"')
RE_PIN_TERM = "3 working days"
_MAX_TEXT = 500
_MAX_PREFIX = 200
_MAX_CAPABILITIES = 20
_MIN_REASON = 20


class ImageError(Exception):
    """A configuration, build or pin that cannot be used."""


@dataclass(frozen=True)
class OwnImage:
    name: str
    variable: str
    dockerfile: str
    target: str
    inputs: tuple[str, ...]

    @property
    def short(self) -> str:
        return self.name.rsplit("/", 1)[-1]


@dataclass(frozen=True)
class Deviation:
    compose: str
    service: str
    rule: str
    reason: str
    capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    platforms: tuple[str, ...]
    images: tuple[OwnImage, ...]
    deviations: tuple[Deviation, ...]


# --- configuration -------------------------------------------------------------


def _texts(entry: object, allowed: set[str], where: str) -> dict[str, str]:
    if not isinstance(entry, dict):
        raise ImageError(f"{where}: a table is expected")
    unknown = sorted(set(entry) - allowed)
    missing = sorted(allowed - set(entry))
    if unknown or missing:
        raise ImageError(f"{where}: unknown fields {unknown}, missing fields {missing}")
    for key, value in entry.items():
        if not isinstance(value, str) or not value.strip() or len(value) > _MAX_TEXT:
            raise ImageError(f"{where}.{key}: a non-empty text of at most {_MAX_TEXT} characters")
    return entry


def _inside(root: Path, rel: object, where: str, *, directory: bool = False) -> str:
    path = Path(str(rel))
    target = root / path
    exists = target.is_file() or (directory and target.is_dir())
    if (
        not isinstance(rel, str)
        or path.is_absolute()
        or ".." in path.parts
        or target.is_symlink()
        or not exists
    ):
        raise ImageError(f"{where}: {rel!r} is not a path inside the repository")
    return path.as_posix()


def _capabilities(listed: object, rule: str, where: str) -> tuple[str, ...]:
    """The capability names of a deviation: required for ``capabilities``, refused else."""
    if rule != "capabilities":
        if listed is not None:
            raise ImageError(f"{where}: capabilities belongs to the rule 'capabilities' only")
        return ()
    if (
        not isinstance(listed, list)
        or not listed
        or len(listed) > _MAX_CAPABILITIES
        or not all(isinstance(c, str) and _CAPABILITY.match(c) for c in listed)
        or len(set(listed)) != len(listed)
    ):
        raise ImageError(
            f"{where}: capabilities must list each added capability once, like ['CHOWN']"
        )
    return tuple(sorted(listed))


def _image(root: Path, raw: object, where: str) -> OwnImage:
    inputs = raw.get("inputs") if isinstance(raw, dict) else None
    plain = {k: v for k, v in raw.items() if k != "inputs"} if isinstance(raw, dict) else raw
    entry = _texts(plain, {"name", "variable", "dockerfile", "target"}, where)
    if not _NAME.match(entry["name"]) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", entry["variable"]):
        raise ImageError(f"{where}: name or variable is not well formed")
    if not re.fullmatch(r"[a-z][a-z0-9-]*", entry["target"]):
        raise ImageError(f"{where}: target is not a stage name")
    if not isinstance(inputs, list) or not inputs or len(set(map(str, inputs))) != len(inputs):
        raise ImageError(f"{where}: inputs must list each file or directory of the build once")
    checked = tuple(_inside(root, item, f"{where}.inputs", directory=True) for item in inputs)
    dockerfile = _inside(root, entry["dockerfile"], where)
    return OwnImage(entry["name"], entry["variable"], dockerfile, entry["target"], checked)


def load_config(root: Path) -> Config:
    """Read and validate ``docker/images.toml``; unknown fields are refused."""
    try:
        data = tomllib.loads((root / CONFIG_PATH).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ImageError(f"{CONFIG_PATH}: {exc}") from exc
    unknown = sorted(set(data) - {"version", "platforms", "image", "deviation"})
    if unknown:
        raise ImageError(f"{CONFIG_PATH}: unknown fields {unknown}")
    if data.get("version") != 1:
        raise ImageError(f"{CONFIG_PATH}: version must be 1")
    platforms = data.get("platforms")
    if (
        not isinstance(platforms, list)
        or not platforms
        or not all(isinstance(p, str) and re.fullmatch(r"linux/[a-z0-9]+", p) for p in platforms)
    ):
        raise ImageError(f"{CONFIG_PATH}: platforms must be a list like ['linux/amd64']")
    images = tuple(
        _image(root, raw, f"{CONFIG_PATH}: image[{index}]")
        for index, raw in enumerate(data.get("image") or [])
    )
    if not images:
        raise ImageError(f"{CONFIG_PATH}: no image declared")
    deviations = []
    for index, raw in enumerate(data.get("deviation") or []):
        where = f"{CONFIG_PATH}: deviation[{index}]"
        listed = raw.get("capabilities") if isinstance(raw, dict) else None
        plain = (
            {k: v for k, v in raw.items() if k != "capabilities"} if isinstance(raw, dict) else raw
        )
        entry = _texts(plain, {"compose", "service", "rule", "reason"}, where)
        if entry["rule"] not in RULES:
            raise ImageError(f"{where}: rule must be one of {list(RULES)}")
        capabilities = _capabilities(listed, entry["rule"], where)
        compose = _inside(root, entry["compose"], where)
        deviations.append(
            Deviation(compose, entry["service"], entry["rule"], entry["reason"], capabilities)
        )
    return Config(tuple(platforms), images, tuple(deviations))


# --- references ----------------------------------------------------------------


def split_ref(ref: str) -> tuple[str, str | None, str | None]:
    """``name[:tag][@digest]`` as (name, tag, digest)."""
    rest, _, digest = ref.partition("@")
    name, tag = rest, None
    colon = rest.rfind(":")
    if colon > rest.rfind("/"):
        name, tag = rest[:colon], rest[colon + 1 :]
    return name, tag, digest or None


def pin_problems(ref: str) -> list[str]:
    """Why ``ref`` is not ``name:version@sha256:digest``; empty when it is."""
    name, tag, digest = split_ref(ref)
    problems = []
    if not _NAME.match(name):
        problems.append("the name is not a lowercase image name")
    if tag is None:
        problems.append("no tag")
    elif not _TAG.match(tag) or set(re.split(r"[._-]", tag.lower())) & MOVING:
        problems.append(f"the tag {tag!r} moves (latest, dev or a branch are refused)")
    elif not _VERSION_TAG.match(tag):
        problems.append(f"the tag {tag!r} names no fixed version")
    if digest is None:
        problems.append("no digest (name:version@sha256:...)")
    elif not _DIGEST.match(digest):
        problems.append("the digest is not sha256 with 64 hex digits")
    return problems


# --- compose file --------------------------------------------------------------


def delivery_files(root: Path) -> list[Path]:
    """Compose files of the delivery (the add-on package)."""
    return sorted(path for path in root.glob(DELIVERY_GLOB) if path.is_file())


def _image_of(service: dict[str, Any]) -> tuple[str | None, str | None]:
    """(variable, reference) of a service's ``image``."""
    raw = str(service.get("image") or "").strip()
    found = _VARIABLE.match(raw)
    if found:
        return found["var"], found["default"]
    return None, raw or None


def _example(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    pairs = (
        re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", line)
        for line in path.read_text(encoding="utf-8").splitlines()
    )
    return {m[1]: m[2].strip() for m in pairs if m}


def _manifest(path: Path) -> tuple[str | None, dict[str, str]]:
    if not path.is_file():
        return None, {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    components = {
        str(c["image_var"]): str(c.get("version"))
        for c in data.get("components") or []
        if isinstance(c, dict) and c.get("image_var")
    }
    return (str(data["version"]) if data.get("version") is not None else None), components


def _nonroot_user(user: object) -> bool | None:
    """True for a numeric user that is not 0, False for root, None when not numeric.

    Only ``uid[:gid]`` in decimal digits counts as numeric; the uid is compared as
    a number, so ``00`` or ``0000:1`` are root as well.
    """
    text = str(user)
    if isinstance(user, bool) or not _USER.match(text):
        return False if text.split(":", 1)[0] == "root" else None
    return int(text.split(":", 1)[0]) != 0


def _mount_problems(service: dict[str, Any]) -> list[str]:
    """The runtime socket, the host root and the directories that hold the socket."""
    problems = []
    for volume in service.get("volumes") or []:
        if isinstance(volume, dict):
            source = str(volume.get("source") or "")
        else:
            source = _VARIABLE_DEFAULT.sub(r"\1", str(volume)).split(":", 1)[0]
        source = _VARIABLE_DEFAULT.sub(r"\1", source).strip()
        if "docker.sock" in source or "containerd.sock" in source:
            problems.append("mounting the container runtime socket is refused")
        if not source.startswith("/"):
            continue
        # normpath keeps a leading "//"; the kernel reads it as "/".
        path = "/" + posixpath.normpath(source).lstrip("/")
        if path in HOST_DIRECTORIES or path.startswith(_SOCKET_PARENTS):
            problems.append(
                f"mounting the host directory {source} is refused"
                " (the host root or a directory with the runtime socket)"
            )
    return problems


def _escape_problems(service: dict[str, Any]) -> list[str]:
    """Settings that leave the container's confinement; no deviation can allow them."""
    problems = []
    for key in HOST_NAMESPACES:
        value = str(service.get(key) or "").strip().lower()
        if value == "host":
            problems.append(f"{key}: the host namespace is refused")
        elif value.startswith(("container:", "service:")):
            problems.append(f"{key}: the namespace of another container is refused")
    for option in service.get("security_opt") or []:
        text = str(option).strip().lower()
        if _UNCONFINED.match(text):
            problems.append(f"security_opt {option}: an unconfined profile is refused")
        elif _LABEL_OFF.match(text):
            problems.append(f"security_opt {option}: switching the label off is refused")
        elif text.startswith("no-new-privileges") and text != "no-new-privileges:true":
            problems.append(f"security_opt {option}: contradicts no-new-privileges:true")
    if service.get("devices") or service.get("device_cgroup_rules"):
        problems.append("devices are refused")
    if service.get("group_add"):
        problems.append("group_add: additional groups are refused")
    if service.get("sysctls"):
        problems.append("sysctls: kernel settings are refused")
    return problems + _mount_problems(service)


def _service_problems(name: str, service: dict[str, Any]) -> tuple[list[str], set[str]]:
    """Problems of one service and the rules it deviates from."""
    problems, deviates = [], set()
    if "build" in service:
        problems.append("build: a delivery runs released images only")
    if service.get("read_only") is not True:
        problems.append("read_only must be true")
    if service.get("cap_drop") != ["ALL"]:
        problems.append("cap_drop must be [ALL]")
    if "no-new-privileges:true" not in (service.get("security_opt") or []):
        problems.append("security_opt lacks no-new-privileges:true")
    if service.get("privileged"):
        problems.append("privileged is refused")
    problems += _escape_problems(service)
    if service.get("cap_add"):
        deviates.add("capabilities")
    if "user" not in service:
        # Without `user` the image decides, and an image can change between pins.
        deviates.add("root")
    elif service["user"] == CONFIG_OWNER:
        deviates.add("config-owner")
    else:
        nonroot = _nonroot_user(service["user"])
        if nonroot is None:
            problems.append(f"user must be numeric (uid[:gid]) or {CONFIG_OWNER}")
        elif not nonroot:
            deviates.add("root")
    return [f"{name}: {p}" for p in problems], deviates


def compose_problems(root: Path, compose: Path, config: Config) -> list[str]:
    """Rule findings of one compose file with its manifest and example environment."""
    rel = compose.relative_to(root).as_posix()
    data = yaml.safe_load(compose.read_text(encoding="utf-8")) or {}
    services = data.get("services") or {}
    own = {image.name: image for image in config.images}
    version, components = _manifest(compose.parent / "papaia-app.yaml")
    example = _example(compose.parent / ".env.example")
    mine = [d for d in config.deviations if d.compose == rel]
    allowed = {(d.service, d.rule) for d in mine}
    listed = {d.service: tuple(sorted(d.capabilities)) for d in mine if d.rule == "capabilities"}
    problems: list[str] = []
    found: set[tuple[str, str]] = set()
    for name, service in services.items():
        if not isinstance(service, dict):
            continue
        variable, ref = _image_of(service)
        if not ref:
            problems.append(f"{name}: image has no default (${{VAR:-name:version@sha256:...}})")
        else:
            problems += [f"{name}: image {ref}: {p}" for p in pin_problems(ref)]
            ref_name, tag, _ = split_ref(ref)
            image = own.get(ref_name)
            if image and variable != image.variable:
                problems.append(f"{name}: {ref_name} must be set through {image.variable}")
            if image and version and tag != version:
                problems.append(f"{name}: image tag {tag} is not the manifest version {version}")
            if variable in components and tag != components[variable]:
                problems.append(
                    f"{name}: image tag {tag} is not the component version {components[variable]}"
                )
            if variable and example.get(variable) != ref:
                problems.append(f"{name}: .env.example does not name {variable}={ref}")
        service_problems, deviates = _service_problems(name, service)
        problems += service_problems
        found |= {(name, rule) for rule in deviates}
        added = tuple(sorted(str(c) for c in service.get("cap_add") or []))
        if name in listed and added and added != listed[name]:
            problems.append(
                f"{name}: capabilities {list(added)} are not the listed {list(listed[name])}"
                f" in {CONFIG_PATH}"
            )
    problems += [
        f"{service}: {rule} without a reason in {CONFIG_PATH}"
        for service, rule in sorted(found - allowed)
    ]
    problems += [
        f"{service}: stale deviation {rule} in {CONFIG_PATH}"
        for service, rule in sorted(allowed - found)
    ]
    return [f"{rel}: {p}" for p in problems]


# --- Dockerfile ----------------------------------------------------------------


def _instructions(text: str) -> list[tuple[str, str]]:
    joined = re.sub(r"\\\n", " ", text)
    lines = (line.strip() for line in joined.splitlines())
    parts = (line.split(None, 1) for line in lines if line and not line.startswith("#"))
    return [(p[0].upper(), p[1] if len(p) > 1 else "") for p in parts]


def _declared(source: str, inputs: tuple[str, ...]) -> bool:
    path = posixpath.normpath(source.rstrip("/"))
    return any(path == item or path.startswith(f"{item}/") for item in inputs)


def _apt_packages(args: str) -> list[str] | None:
    """``name=version`` of the apt step of the security fixes; None for another step."""
    found = _APT_STEP.fullmatch(" ".join(args.split()))
    return found["packages"].split() if found else None


def apt_versions(dockerfile: str) -> dict[str, str]:
    """The exact versions the apt step of a Dockerfile text pins, by package."""
    pinned: dict[str, str] = {}
    for word, args in _instructions(dockerfile):
        packages = _apt_packages(args) if word == "RUN" else None
        for item in packages or []:
            name, _, version = item.partition("=")
            pinned[name] = version
    return pinned


def _run_problems(tokens: list[str], args: str) -> list[str]:
    """A step without network, the dependency step that reads the package index
    only, or the apt step that takes exact versions from the security archive."""
    if "pip install" in args and "--require-hashes" not in args:
        return ["pip install without --require-hashes"]
    flags = [t for t in tokens if t.startswith("--network")]
    if flags == ["--network=none"]:
        return []
    if "apt-get" in args or "apt " in args:
        packages = None if flags else _apt_packages(args)
        names = [p.split("=", 1)[0] for p in packages or []]
        if packages is None or len(set(names)) != len(names):
            return [
                "an apt step takes each package once in an exact version from"
                f" {SECURITY_ARCHIVE} only, upgrades only, and removes lists and logs"
                " (docs/images.md)"
            ]
        return []
    if flags or not args.startswith("pip install "):
        return [f"RUN {args[:60]!r}: a step without --network=none other than pip install"]
    sources = [t for t in tokens if t in ("--index-url", "-i") or t.startswith("--index-url=")]
    others = [
        t
        for t in tokens
        if t.split("=", 1)[0] in ("--extra-index-url", "--find-links", "-f", "--trusted-host")
    ]
    index = tokens[tokens.index("--index-url") + 1] if "--index-url" in tokens else None
    if sources != ["--index-url"] or index != PACKAGE_INDEX or others:
        return [f"pip install must name --index-url {PACKAGE_INDEX} and no other source"]
    return []


def dockerfile_problems(root: Path, image: OwnImage) -> list[str]:
    """Pinned bases, declared inputs, hashed dependencies, a labelled non-root target."""
    problems: list[str] = []
    stages: list[str] = []
    users: dict[str, str] = {}
    labelled: set[str] = set()
    apt_steps = 0
    current = ""
    for word, args in _instructions((root / image.dockerfile).read_text(encoding="utf-8")):
        tokens = [t for t in args.split() if not t.startswith("--platform=")]
        if word == "FROM" and tokens:
            if tokens[0] not in stages:
                problems += [f"FROM {tokens[0]}: {p}" for p in pin_problems(tokens[0])]
            named = len(tokens) == 3 and tokens[1].upper() == "AS"  # noqa: PLR2004
            current = tokens[2] if named else str(len(stages))
            stages.append(current)
        elif word == "ADD":
            problems.append("ADD is refused; COPY a declared input")
        elif word == "COPY":
            source = next((t[7:] for t in tokens if t.startswith("--from=")), None)
            if source is not None:
                if source not in stages and not source.isdigit():
                    problems += [f"COPY --from={source}: {p}" for p in pin_problems(source)]
                continue
            paths = [t for t in tokens if not t.startswith("--")][:-1]
            problems += [
                f"COPY {p}: not a declared input of {CONFIG_PATH}"
                for p in paths
                if not _declared(p, image.inputs)
            ]
        elif word == "RUN":
            problems += _run_problems(tokens, args)
            apt_steps += "apt-get" in args or "apt " in args
        elif word == "USER":
            users[current] = args.strip()
        elif word == "LABEL" and 'org.opencontainers.image.version="${VERSION}"' in args:
            labelled.add(current)
    if apt_steps > 1:
        problems.append("only one apt step may reach the network")
    if image.target not in stages:
        problems.append(f"no stage named {image.target}")
    else:
        if not _nonroot_user(users.get(image.target, "root")):
            problems.append(f"stage {image.target}: USER must be a numeric user other than 0")
        if image.target not in labelled:
            problems.append(
                f"stage {image.target}: no label org.opencontainers.image.version from VERSION"
            )
    return [f"{image.dockerfile}: {p}" for p in problems]


# --- Debian packages of the built image -------------------------------------------


def _version_parts(version: object) -> tuple[int, str, str]:
    """(epoch, upstream, revision) of a Debian version; another text is refused."""
    if (
        not isinstance(version, str)
        or len(version) > _MAX_DEB_VERSION
        or not _DEB_VERSION_FULL.match(version)
    ):
        raise ImageError(f"{version!r} is not a Debian version")
    epoch, _, rest = version.partition(":") if ":" in version else ("0", "", version)
    upstream, dash, revision = rest.rpartition("-")
    if not dash:
        upstream, revision = rest, "0"
    return int(epoch), upstream, revision


def _order(char: str) -> int:
    """dpkg's order of a non-digit: ``~`` before the end, letters before the rest."""
    if char == "~":
        return -1
    return ord(char) if char.isalpha() else ord(char) + 256


def _lead(text: str, *, digits: bool) -> str:
    """The longest start of ``text`` of digits only, or of non-digits only."""
    end = 0
    while end < len(text) and text[end].isdigit() == digits:
        end += 1
    return text[:end]


def _compare_part(left: str, right: str) -> int:
    """dpkg's comparison of an upstream version or a revision."""
    while left or right:
        left_text, right_text = _lead(left, digits=False), _lead(right, digits=False)
        for index in range(max(len(left_text), len(right_text))):
            a = _order(left_text[index]) if index < len(left_text) else 0
            b = _order(right_text[index]) if index < len(right_text) else 0
            if a != b:
                return -1 if a < b else 1
        left, right = left[len(left_text) :], right[len(right_text) :]
        left_digits, right_digits = _lead(left, digits=True), _lead(right, digits=True)
        a, b = int(left_digits or 0), int(right_digits or 0)
        if a != b:
            return -1 if a < b else 1
        left, right = left[len(left_digits) :], right[len(right_digits) :]
    return 0


def debian_compare(left: str, right: str) -> int:
    """Below 0, 0 or above 0 as ``left`` is older than, equal to or newer than ``right``."""
    a, b = _version_parts(left), _version_parts(right)
    if a[0] != b[0]:
        return -1 if a[0] < b[0] else 1
    return _compare_part(a[1], b[1]) or _compare_part(a[2], b[2])


def _blob(layout: Path, digest: object) -> Path:
    if not isinstance(digest, str) or not _DIGEST.match(digest):
        raise ImageError(f"{layout}: {digest!r} is not a sha256 digest")
    return layout / "blobs" / "sha256" / digest[7:]


def _hidden(name: str) -> bool:
    """A whiteout in a later layer that removes the package database."""
    parts = DPKG_STATUS.split("/")
    folder, _, base = name.rpartition("/")
    if base == ".wh..wh..opq":
        return DPKG_STATUS.startswith(f"{folder}/")
    if base.startswith(".wh."):
        hidden = f"{folder}/{base[4:]}" if folder else base[4:]
        return hidden in ("/".join(parts[:i]) for i in range(1, len(parts) + 1))
    return False


def image_packages(layout: Path) -> dict[str, str]:
    """Installed Debian packages and versions of one platform's OCI layout.

    The package database of the last layer that writes it counts; the layers
    are read in memory, nothing is unpacked.
    """
    try:
        top = json.loads((layout / "index.json").read_text(encoding="utf-8"))["manifests"][0]
        manifest = json.loads(_blob(layout, top["digest"]).read_text(encoding="utf-8"))
        layers = [_blob(layout, layer["digest"]) for layer in manifest["layers"]]
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise ImageError(f"{layout}: not the layout of a built platform ({exc})") from exc
    status: bytes | None = None
    for layer in layers:
        try:
            with tarfile.open(layer, mode="r:*") as tar:
                for member in tar:
                    name = member.name.removeprefix("./")
                    if _hidden(name):
                        status = None
                    elif name == DPKG_STATUS and member.isfile():
                        if member.size > _MAX_STATUS:
                            raise ImageError(f"{layer}: the package database is too large")
                        handle = tar.extractfile(member)
                        status = handle.read() if handle is not None else None
        except (OSError, tarfile.TarError) as exc:
            raise ImageError(f"{layer}: not a readable layer ({exc})") from exc
    if status is None:
        raise ImageError(f"{layout}: the image has no package database ({DPKG_STATUS})")
    packages: dict[str, str] = {}
    for paragraph in status.decode("utf-8", errors="replace").split("\n\n"):
        fields = dict(
            line.split(": ", 1)
            for line in paragraph.splitlines()
            if re.match(r"^[A-Za-z-]+: ", line)
        )
        if fields.get("Status", "").endswith(" installed") and "Package" in fields:
            packages[fields["Package"]] = fields.get("Version", "")
    return packages


def package_problems(installed: dict[str, str], pinned: dict[str, str], platform: str) -> list[str]:
    """A pinned package that is missing or older in the image of ``platform``."""
    problems = []
    for name, version in sorted(pinned.items()):
        found = installed.get(name)
        if found is None:
            problems.append(f"{platform}: {name} is not installed, the apt step pins {version}")
        elif debian_compare(found, version) < 0:
            problems.append(f"{platform}: {name} {found} is older than the pinned {version}")
    return problems


def check_packages(root: Path, config: Config, image: OwnImage, out: Path) -> list[str]:
    """Print each pinned package per platform like ``dpkg-query -W``; return the problems."""
    pinned = apt_versions((root / image.dockerfile).read_text(encoding="utf-8"))
    problems = []
    for platform in config.platforms:
        installed = image_packages(out / f"{image.short}.{platform.split('/', 1)[1]}")
        for name in sorted(pinned):
            print(f"{platform} {name} {installed.get(name, '(not installed)')}")
        problems += package_problems(installed, pinned, platform)
    return problems


# --- accepted findings -----------------------------------------------------------


def as_date(value: object) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return None
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _scope(entry: dict[str, Any]) -> bool:
    """At least one of ``paths`` and ``purls``, each a list of non-empty texts."""
    scopes = [entry[key] for key in ("paths", "purls") if key in entry]
    return bool(scopes) and all(
        isinstance(scope, list)
        and scope
        and all(isinstance(item, str) and item.strip() for item in scope)
        for scope in scopes
    )


def _reason(entry: dict[str, Any], where: str) -> list[str]:
    statement = entry.get("statement")
    if not isinstance(statement, str) or not _MIN_REASON < len(statement.strip()) <= _MAX_TEXT * 4:
        return [f"{where}: statement must give the reason"]
    return []


def _own_entry_problems(entry: dict[str, Any], where: str, today: datetime.date) -> list[str]:
    """An entry for the own image: scoped, reasoned and limited to 90 days."""
    problems = []
    unknown = sorted(set(entry) - _OWN_FIELDS)
    if unknown:
        problems.append(f"{where}: unknown fields {unknown}")
    if not _scope(entry):
        problems.append(f"{where}: paths or purls must name where the finding is accepted")
    problems += _reason(entry, where)
    end = as_date(entry.get("expired_at"))
    limit = today + datetime.timedelta(days=EXCEPTION_DAYS)
    if end is None:
        problems.append(f"{where}: expired_at must be a date YYYY-MM-DD")
    elif end > limit:
        problems.append(
            f"{where}: expired_at {end} is more than {EXCEPTION_DAYS} days ahead of {today}"
        )
    return problems


def pinned_match(image: str, pinned: Collection[str]) -> str | None:
    """The pinned reference ``image`` names (same name and digest, same tag if it has one)."""
    name, tag, digest = split_ref(image)
    for ref in pinned:
        ref_name, ref_tag, ref_digest = split_ref(ref)
        if (name, digest) == (ref_name, ref_digest) and tag in (None, ref_tag):
            return ref
    return None


def _image_problems(image: object, where: str, pinned: Collection[str]) -> list[str]:
    if not isinstance(image, str) or len(image) > _MAX_PREFIX * 2:
        return [f"{where}: image must name repository@sha256:digest"]
    name, _, digest = split_ref(image)
    if not _NAME.match(name) or digest is None or not _DIGEST.match(digest):
        return [f"{where}: image must name repository@sha256:digest (digest scope)"]
    if pinned_match(image, pinned) is None:
        return [f"{where}: image {image} is not pinned by the delivery; remove the entry"]
    return []


def _term_problems(entry: dict[str, Any], where: str, today: datetime.date) -> list[str]:
    added, expires = as_date(entry.get("added")), as_date(entry.get("expires"))
    problems = []
    if added is None:
        problems.append(f"{where}: added must be a date YYYY-MM-DD")
    elif added > today:
        problems.append(f"{where}: added {added} lies in the future")
    if expires is None:
        problems.append(f"{where}: expires must be a date YYYY-MM-DD")
    elif expires < today:
        problems.append(f"{where}: expired on {expires}; rebuild, re-pin or remove the entry")
    if added is not None and expires is not None:
        if expires <= added:
            problems.append(f"{where}: expires {expires} must lie after added {added}")
        elif expires - added > datetime.timedelta(days=THIRD_PARTY_DAYS):
            problems.append(
                f"{where}: expires {expires} is more than {THIRD_PARTY_DAYS} days after added"
            )
    signature = entry.get("countersignature")
    if signature != "pending":
        signed = _SIGNED.match(signature) if isinstance(signature, str) else None
        day = as_date(signed[1]) if signed else None
        if day is None or day > today or (added is not None and day < added):
            problems.append(
                f"{where}: countersignature must be 'pending' or 'signed YYYY-MM-DD' "
                "(not before added, not in the future)"
            )
    return problems


def _third_party_problems(
    entry: dict[str, Any], where: str, today: datetime.date, pinned: Collection[str]
) -> list[str]:
    """A fixable finding of one pinned third-party digest and one package, 14 days at most."""
    problems = []
    unknown = sorted(set(entry) - _THIRD_PARTY_FIELDS)
    if unknown:
        problems.append(f"{where}: unknown fields {unknown}")
    problems += _image_problems(entry.get("image"), where, pinned)
    package = entry.get("package")
    if not isinstance(package, str) or not _PACKAGE.match(package):
        problems.append(f"{where}: package must name one package")
    problems += _reason(entry, where)
    return problems + _term_problems(entry, where, today)


def exception_problems(
    data: object, today: datetime.date, *, pinned: Collection[str] = ()
) -> list[str]:
    """Why an entry of the exception file does not hold its rules (docs/images.md).

    An entry with ``image`` is a third-party entry: one pinned digest, one
    package, at most 14 days, countersignature pending or signed. Any other entry
    is an entry of the own image or of a lock file: scoped by paths or purls, at
    most 90 days.
    """
    if data is None:
        return []
    if not isinstance(data, dict) or set(data) - {"vulnerabilities"}:
        return [f"{EXCEPTIONS_PATH}: only the list 'vulnerabilities' is allowed"]
    entries = data.get("vulnerabilities") or []
    if not isinstance(entries, list):
        return [f"{EXCEPTIONS_PATH}: 'vulnerabilities' must be a list"]
    problems = []
    seen: set[tuple[str, ...]] = set()
    for index, entry in enumerate(entries):
        where = f"{EXCEPTIONS_PATH}: vulnerabilities[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: a table is expected")
            continue
        if not _EXCEPTION_ID.match(str(entry.get("id"))):
            problems.append(f"{where}: id names no finding")
        if "image" in entry:
            problems += _third_party_problems(entry, where, today, pinned)
            key = (
                "image",
                str(entry.get("id")),
                str(entry.get("image")),
                str(entry.get("package")),
            )
            if key in seen:
                problems.append(f"{where}: the same id, image and package are listed twice")
            seen.add(key)
        else:
            problems += _own_entry_problems(entry, where, today)
    return problems


def check(root: Path, today: datetime.date | None = None) -> list[str]:
    """Every finding of the tree."""
    config = load_config(root)
    problems: list[str] = []
    for image in config.images:
        problems += dockerfile_problems(root, image)
    for compose in delivery_files(root):
        problems += compose_problems(root, compose, config)
    exceptions = root / EXCEPTIONS_PATH
    if exceptions.is_file():
        try:
            data = yaml.safe_load(exceptions.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            return [*problems, f"{EXCEPTIONS_PATH}: {exc}"]
        today = today or datetime.datetime.now(tz=datetime.UTC).date()
        problems += exception_problems(data, today, pinned=foreign_refs(root, config))
    return problems


def delivery_refs(root: Path) -> list[str]:
    """Every image reference the delivery names, once."""
    refs = set()
    for compose in delivery_files(root):
        services = (yaml.safe_load(compose.read_text(encoding="utf-8")) or {}).get("services") or {}
        refs |= {ref for _, ref in map(_image_of, services.values()) if ref}
    return sorted(refs)


def foreign_refs(root: Path, config: Config) -> list[str]:
    """The pinned images not built here; an empty list is an error, never an empty scan."""
    own = {image.name for image in config.images}
    refs = [ref for ref in delivery_refs(root) if split_ref(ref)[0] not in own]
    if not refs:
        raise ImageError("the delivery names no image besides the ones built here")
    return refs


# --- release check and upstream tags ---------------------------------------------


def _exceptions(root: Path) -> object:
    path = root / EXCEPTIONS_PATH
    if not path.is_file():
        return None
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ImageError(f"{EXCEPTIONS_PATH}: {exc}") from exc


def _entries(data: object) -> list[dict[str, Any]]:
    if data is None:
        return []
    if not isinstance(data, dict) or not isinstance(data.get("vulnerabilities") or [], list):
        raise ImageError(f"{EXCEPTIONS_PATH}: only the list 'vulnerabilities' is allowed")
    return [entry for entry in data.get("vulnerabilities") or [] if isinstance(entry, dict)]


def unsigned_entries(data: object) -> list[str]:
    """Every third-party entry without ``signed YYYY-MM-DD``: no release while one is left.

    The scan gate of milestone branches lets a pending entry waive its finding;
    a release tag needs the countersignature of the security officer on each.
    """
    found = []
    for entry in _entries(data):
        if "image" not in entry:
            continue
        signature = entry.get("countersignature")
        if isinstance(signature, str) and _SIGNED.match(signature):
            continue
        state = signature if isinstance(signature, str) and len(signature) < _MAX_TEXT else "none"
        found.append(
            f"{entry.get('id')} {entry.get('package')} {entry.get('image')}: "
            f"countersignature {state!r}, not signed"
        )
    return found


def release_problems(root: Path) -> list[str]:
    return unsigned_entries(_exceptions(root))


_FROM_FILE: Any = object()


def exception_refs(root: Path, config: Config, *, data: object = _FROM_FILE) -> list[str]:
    """The pinned third-party references an entry of the exception file names."""
    if data is _FROM_FILE:
        data = _exceptions(root)
    pinned = foreign_refs(root, config)
    named = {
        pinned_match(entry["image"], pinned)
        for entry in _entries(data)
        if isinstance(entry.get("image"), str)
    }
    return sorted(ref for ref in named if ref is not None)


def upstream_moves(refs: Collection[str], fetch: Callable[[str], bytes]) -> list[str]:
    """Each pinned reference whose tag now points to another digest.

    ``fetch`` gives the exact bytes the registry serves for ``name:tag``; their
    sha256 is the digest the tag points to.
    """
    moves = []
    for ref in refs:
        name, tag, digest = split_ref(ref)
        if tag is None or digest is None or "/" not in name or pin_problems(ref):
            raise ImageError(f"{ref!r} is not a pinned name:version@sha256:digest")
        current = "sha256:" + hashlib.sha256(fetch(f"{name}:{tag}")).hexdigest()
        if current != digest:
            moves.append(
                f"{name}:{tag} now points to {current}; the delivery pins {digest}: "
                f"re-pin within {RE_PIN_TERM} (docs/images.md)"
            )
    return moves


def _registry_of(name: str) -> tuple[str, str]:
    """``(api host, repository)`` of a fully named image."""
    host, _, repository = name.partition("/")
    if not repository or not ("." in host or ":" in host) or not _NAME.match(name):
        raise ImageError(f"{name!r} names no registry host")
    return REGISTRY_HOSTS.get(host, host), repository


def _open(request: urllib.request.Request, limit: int) -> tuple[bytes, Any]:
    if urllib.parse.urlsplit(request.full_url).scheme != "https":
        raise ImageError(f"registry address {request.full_url!r} is not https")
    with urllib.request.urlopen(request, timeout=REGISTRY_TIMEOUT) as answer:  # noqa: S310
        body = answer.read(limit + 1)
        headers = answer.headers
    if len(body) > limit:
        raise ImageError(f"the answer of {request.full_url} exceeds {limit} bytes")
    return body, headers


def _pull_token(challenge: str, repository: str) -> str:
    """An anonymous pull token for ``repository`` from the realm the registry names."""
    scheme, _, params = challenge.partition(" ")
    fields = dict(_CHALLENGE.findall(params))
    realm = fields.get("realm", "")
    if scheme.lower() != "bearer" or urllib.parse.urlsplit(realm).scheme != "https":
        raise ImageError("the registry asks for a sign-in other than an anonymous token")
    query = {"scope": f"repository:{repository}:pull"}
    if fields.get("service"):
        query["service"] = fields["service"]
    url = f"{realm}?{urllib.parse.urlencode(query)}"
    body, _ = _open(urllib.request.Request(url), _MAX_TOKEN_ANSWER)  # noqa: S310
    try:
        answer = json.loads(body)
    except ValueError as exc:
        raise ImageError("the token answer of the registry is no JSON") from exc
    token = answer.get("token") or answer.get("access_token") if isinstance(answer, dict) else None
    if not isinstance(token, str) or not token or len(token) > _MAX_TOKEN_ANSWER:
        raise ImageError("the registry gave no anonymous pull token")
    return token


def registry_index(tagged: str) -> bytes:
    """The exact bytes of the index (or manifest) the registry serves for ``name:tag``."""
    name, tag, digest = split_ref(tagged)
    if tag is None or digest is not None or not _TAG.match(tag):
        raise ImageError(f"{tagged!r} is not name:tag")
    host, repository = _registry_of(name)
    url = f"https://{host}/v2/{repository}/manifests/{tag}"
    headers = {"Accept": ", ".join(INDEX_TYPES)}
    try:
        try:
            body, answer = _open(urllib.request.Request(url, headers=headers), _MAX_INDEX)  # noqa: S310
        except urllib.error.HTTPError as exc:
            challenge = exc.headers.get("WWW-Authenticate", "") if exc.code == 401 else ""  # noqa: PLR2004
            if not challenge:
                raise
            token = _pull_token(challenge, repository)
            headers["Authorization"] = f"Bearer {token}"
            body, answer = _open(urllib.request.Request(url, headers=headers), _MAX_INDEX)  # noqa: S310
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "code", None) or getattr(exc, "reason", None) or type(exc).__name__
        raise ImageError(f"the registry did not give the index of {name}:{tag} ({reason})") from exc
    kind = str(answer.get("Content-Type", "")).split(";")[0].strip()
    if kind not in INDEX_TYPES:
        raise ImageError(f"the registry answered {name}:{tag} with {kind!r}, not an index")
    served = answer.get("Docker-Content-Digest")
    if served and served != "sha256:" + hashlib.sha256(body).hexdigest():
        raise ImageError(f"the registry digest of {name}:{tag} does not match the bytes it served")
    return body


# --- version, build and pin ------------------------------------------------------


def release_version(root: Path) -> str:
    """The version of the release: manifest, project and package name one ``X.Y.Z``."""
    version, _ = _manifest(root / MANIFEST_PATH)
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    package = re.search(
        r'^__version__ = "([^"]+)"$',
        (root / "src" / "app" / "__init__.py").read_text(encoding="utf-8"),
        re.M,
    )
    if (
        not version
        or not _SEMVER.match(version)
        or project.get("version") != version
        or package is None
        or package[1] != version
    ):
        raise ImageError(
            "the manifest, pyproject.toml and app.__version__ must name one version X.Y.Z"
        )
    return version


def checked_prefix(prefix: object) -> str:
    """``host[:port][/path]`` in lowercase and nothing else, or an error."""
    if not isinstance(prefix, str) or not _PREFIX.fullmatch(prefix) or len(prefix) > _MAX_PREFIX:
        raise ImageError(f"registry prefix {prefix!r} is not host[:port][/path] in lowercase")
    return prefix


def sign_ref(root: Path, config: Config, image: OwnImage, prefix: object) -> str:
    """``prefix/name@digest`` of the pinned image: the one reference signed and verified."""
    return f"{checked_prefix(prefix)}/{image.short}@{pinned_digest(root, image)}"


def build_command(
    root: Path,
    config: Config,
    image: OwnImage,
    *,
    version: str,
    metadata: Path,
    dest: Path | None = None,
    push: str | None = None,
) -> list[str]:
    """The buildx call; every setting that shapes the bytes is named."""
    if not _SEMVER.match(version):
        raise ImageError(f"version {version!r} is not X.Y.Z")
    output = ["rewrite-timestamp=true", "oci-mediatypes=true", "compression=gzip"]
    if push is not None:
        prefix = checked_prefix(push)
        # unpack=false: the engine's own image store would refuse the fixed times.
        output = [
            "type=image",
            f"name={prefix}/{image.short}:{version}",
            "push=true",
            "unpack=false",
            *output,
        ]
    elif dest is not None:
        output = ["type=oci", f"dest={dest}", *output]
    else:
        raise ImageError("either an archive or a registry prefix is needed")
    return [
        "docker", "buildx", "build",
        "--file", str(root / image.dockerfile),
        "--target", image.target,
        "--platform", ",".join(config.platforms),
        "--provenance=false", "--sbom=false",
        "--build-arg", f"VERSION={version}",
        "--build-arg", "SOURCE_DATE_EPOCH=0",
        "--metadata-file", str(metadata),
        "--output", ",".join(output),
        str(root),
    ]  # fmt: skip


def read_digest(metadata: Path) -> str:
    """The digest of the built index from the build record of buildx."""
    try:
        digest = json.loads(metadata.read_text(encoding="utf-8")).get("containerimage.digest")
    except (OSError, ValueError, AttributeError) as exc:
        raise ImageError(f"{metadata}: no build record ({exc})") from exc
    if not isinstance(digest, str) or not _DIGEST.match(digest):
        raise ImageError(f"{metadata}: the build recorded no sha256 digest")
    return digest


def dirty_inputs(root: Path, image: OwnImage) -> list[str]:
    """Inputs of the build that differ from the commit, new files included."""
    done = subprocess.run(
        [
            "git", "-C", str(root), "status", "--porcelain", "--untracked-files=all", "--",
            *image.inputs, image.dockerfile, ".dockerignore",
        ],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise ImageError(f"git status failed: {done.stderr.strip()}")
    return [line[3:] for line in done.stdout.splitlines() if line.strip()]


def unpack(archive: Path, out: Path, short: str) -> dict[str, Path]:
    """One OCI layout per platform from the archive of a build, for the scanner.

    The blobs are unpacked once (``<short>.oci``); ``<short>.<arch>`` holds an
    index that names the image of that platform only.
    """
    layout = out / f"{short}.oci"
    shutil.rmtree(layout, ignore_errors=True)
    allowed = re.compile(r"(blobs(/sha256(/[0-9a-f]{64})?)?|index\.json|oci-layout)/?")
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            if not (member.isdir() or member.isfile()) or not allowed.fullmatch(member.name):
                raise ImageError(f"{archive}: unexpected entry {member.name!r}")
        tar.extractall(layout, filter="data")

    def blob(digest: str) -> Any:
        if not _DIGEST.match(digest):
            raise ImageError(f"{archive}: {digest!r} is not a sha256 digest")
        return json.loads((layout / "blobs" / "sha256" / digest[7:]).read_text(encoding="utf-8"))

    result = {}
    try:
        top = json.loads((layout / "index.json").read_text(encoding="utf-8"))["manifests"][0]
        for entry in blob(top["digest"])["manifests"]:
            platform = entry.get("platform") or {}
            arch = str(platform.get("architecture"))
            if platform.get("os") != "linux" or not re.fullmatch(r"[a-z0-9]+", arch):
                continue
            target = out / f"{short}.{arch}"
            shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True)
            (target / "blobs").symlink_to(Path("..") / layout.name / "blobs")
            shutil.copy(layout / "oci-layout", target / "oci-layout")
            index = {"schemaVersion": 2, "manifests": [entry]}
            (target / "index.json").write_text(json.dumps(index), encoding="utf-8")
            result[arch] = target
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ImageError(f"{archive}: not the archive of a multi-platform build ({exc})") from exc
    return result


def checked_cache(folder: Path) -> Path:
    """A cache folder whose name fits into a buildx option list, or an error."""
    text = str(folder)
    parts = [p for p in text.split("/") if p]
    if (
        not parts
        or len(text) > _MAX_CACHE
        or not all(_CACHE_PART.match(p) and p not in (".", "..") for p in parts)
        or "//" in text
    ):
        raise ImageError(f"cache folder {text!r} is not a plain path of letters, digits, ._-")
    return folder


def _cache_options(cache: Path) -> tuple[list[str], Path]:
    """Read the cache when there is one; export next to it, swapped in after success."""
    fresh = cache.with_name(f"{cache.name}.next")
    shutil.rmtree(fresh, ignore_errors=True)
    read = ["--cache-from", f"type=local,src={cache}"] if (cache / "index.json").is_file() else []
    # ignore-error: a cache that cannot be written never fails the build itself.
    write = ["--cache-to", f"type=local,dest={fresh},mode=min,ignore-error=true"]
    return [*read, *write], fresh


def build(  # noqa: PLR0913
    root: Path,
    config: Config,
    image: OwnImage,
    *,
    out: Path,
    push: str | None,
    no_cache: bool,
    cache: Path | None = None,
    attempts: int = BUILD_ATTEMPTS,
) -> str:
    """Build from the committed inputs; into an archive, or to a registry.

    A failed build is run again after a pause, up to ``attempts`` times; layers
    that were done stay in the builder. ``cache`` is a local layer cache for the
    archive build only: the registry build of a release never reads one.
    """
    if not 1 <= attempts <= MAX_ATTEMPTS:
        raise ImageError(f"attempts must be 1 to {MAX_ATTEMPTS}")
    if cache is not None:
        if push is not None:
            raise ImageError("the registry build of a release reads no cache")
        checked_cache(cache)
    version = release_version(root)
    changed = dirty_inputs(root, image)
    if changed:
        raise ImageError(f"{image.name}: uncommitted inputs {changed[:5]}; commit them first")
    out.mkdir(parents=True, exist_ok=True)
    metadata = out / f"{image.short}.build.json"
    dest = None if push is not None else out / f"{image.short}.oci.tar"
    command = build_command(
        root, config, image, version=version, metadata=metadata, dest=dest, push=push
    )
    if no_cache:
        command.insert(3, "--no-cache")
    fresh = None
    if cache is not None and not no_cache:
        options, fresh = _cache_options(cache)
        command[3:3] = options
    for attempt in range(1, attempts + 1):
        done = subprocess.run(command, check=False, env={**os.environ, "SOURCE_DATE_EPOCH": "0"})
        if done.returncode == 0:
            break
        if attempt < attempts:
            pause = RETRY_PAUSES[min(attempt, len(RETRY_PAUSES)) - 1]
            print(
                f"release-images: build failed (exit {done.returncode}),"
                f" attempt {attempt} of {attempts}; again in {pause} s",
                file=sys.stderr,
            )
            time.sleep(pause)
    else:
        raise ImageError(
            f"{image.name}: build failed {attempts} times (last exit {done.returncode})"
        )
    if fresh is not None and cache is not None and (fresh / "index.json").is_file():
        shutil.rmtree(cache, ignore_errors=True)
        fresh.rename(cache)
    if dest is not None:
        unpack(dest, out, image.short)
    return read_digest(metadata)


def verify_pin(root: Path, image: OwnImage, out: Path) -> str:
    """The digest of the last build, when it is the pinned one; a stale pin is an error."""
    built = read_digest(out / f"{image.short}.build.json")
    pinned = pinned_digest(root, image)
    if built != pinned:
        raise ImageError(
            f"{image.name}: the pin is stale: the build gave {built}, the delivery pins"
            f" {pinned}. Pin the build with `make image-pin` (or `python"
            f" scripts/release_images.py pin --digest {built}`) and commit the pin"
        )
    return built


def publish(
    root: Path, config: Config, image: OwnImage, *, out: Path, push: str, no_cache: bool
) -> str:
    """Push the image, and only the pinned one.

    The archive build runs first and must give the digest the delivery pins;
    until then no command names a registry. The registry build then reuses that
    build and is compared again.
    """
    checked_prefix(push)
    pinned = pinned_digest(root, image)
    built = build(root, config, image, out=out, push=None, no_cache=no_cache)
    if built != pinned:
        raise ImageError(
            f"{image.name}: built {built}, the delivery pins {pinned}; nothing was pushed"
        )
    pushed = build(root, config, image, out=out, push=push, no_cache=False)
    if pushed != pinned:
        raise ImageError(
            f"{image.name}: the registry build gave {pushed}, the delivery pins {pinned};"
            f" the tag {release_version(root)} in {push} names an image that must not be"
            " signed: remove it from the registry"
        )
    return pushed


def _pin_targets(root: Path) -> list[Path]:
    composes = delivery_files(root)
    examples = [c.parent / ".env.example" for c in composes]
    return [*composes, *(e for e in examples if e.is_file())]


def pinned_digest(root: Path, image: OwnImage) -> str:
    """The one digest the delivery pins for ``image``."""
    digests = {split_ref(ref)[2] for ref in delivery_refs(root) if split_ref(ref)[0] == image.name}
    if len(digests) != 1 or None in digests:
        raise ImageError(f"{image.name}: the delivery pins {len(digests)} digests, expected one")
    return str(digests.pop())


def pin(root: Path, image: OwnImage, version: str, digest: str) -> list[Path]:
    """Write ``name:version@digest`` wherever the delivery names the image."""
    if not _DIGEST.match(digest) or not _SEMVER.match(version):
        raise ImageError("pin needs a version X.Y.Z and a sha256 digest")
    pattern = re.compile(
        rf"(?<![A-Za-z0-9._/]){re.escape(image.name)}:[A-Za-z0-9_.-]+(?:@sha256:[0-9a-f]+)?"
    )
    changed = []
    for path in _pin_targets(root):
        text = path.read_text(encoding="utf-8")
        new = pattern.sub(f"{image.name}:{version}@{digest}", text)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(path)
    return changed


# --- command line ----------------------------------------------------------------


def _one_image(config: Config, name: str | None) -> OwnImage:
    for image in config.images:
        if name in (None, image.name, image.short):
            return image
    raise ImageError(f"no image named {name!r} in {CONFIG_PATH}")


def _upstream(root: Path, config: Config) -> int:
    refs = exception_refs(root, config)
    if not refs:
        print("upstream: no pinned image has an exception entry")
        return 0
    moves = upstream_moves(refs, registry_index)
    for line in moves:
        print(f"upstream: {line}", file=sys.stderr)
    for ref in refs:
        print(f"upstream: checked {ref}")
    return 1 if moves else 0


def _run(args: argparse.Namespace, root: Path) -> int:
    if args.command == "check":
        problems = check(root)
        for problem in problems:
            print(problem, file=sys.stderr)
        print(f"check-images: {len(delivery_refs(root))} pinned images, {len(problems)} findings")
        return 1 if problems else 0
    if args.command == "version":
        print(release_version(root))
        return 0
    if args.command == "tag" and args.tag != f"v{release_version(root)}":
        raise ImageError(f"tag {args.tag!r} is not v{release_version(root)}")
    if args.command in ("tag", "release-check"):
        unsigned = release_problems(root)
        for line in unsigned:
            print(f"release: {line}", file=sys.stderr)
        if unsigned:
            print(
                f"release: {len(unsigned)} entries of {EXCEPTIONS_PATH} are not countersigned; "
                "no release while an entry is pending",
                file=sys.stderr,
            )
            return 1
        print("release: every exception entry is countersigned")
        return 0
    config = load_config(root)
    if args.command == "upstream":
        return _upstream(root, config)
    if args.command == "refs":
        print("\n".join(foreign_refs(root, config) if args.foreign else delivery_refs(root)))
        return 0
    image = _one_image(config, args.image)
    if args.command == "pinned":
        print(pinned_digest(root, image))
    elif args.command == "built":
        digest = read_digest(Path(args.out) / f"{image.short}.build.json")
        print(f"{image.name}:{release_version(root)}@{digest}")
    elif args.command == "sign-ref":
        print(sign_ref(root, config, image, os.environ.get(PREFIX_VARIABLE, "")))
    elif args.command == "pin":
        for path in pin(root, image, release_version(root), args.digest):
            print(f"pinned {path.relative_to(root)}")
    elif args.command == "packages":
        problems = check_packages(root, config, image, Path(args.out))
        for problem in problems:
            print(f"release-images: {problem}", file=sys.stderr)
        return 1 if problems else 0
    elif args.command == "verify-pin":
        print(f"{image.name}: the build gives the pinned {verify_pin(root, image, Path(args.out))}")
    elif args.command == "push":
        prefix = checked_prefix(os.environ.get(PREFIX_VARIABLE, ""))
        digest = publish(root, config, image, out=Path(args.out), push=prefix, no_cache=False)
        print(f"pushed {prefix}/{image.short}:{release_version(root)}@{digest}")
    else:
        digest = build(
            root,
            config,
            image,
            out=Path(args.out),
            push=None,
            no_cache=args.no_cache,
            cache=Path(args.cache) if args.cache is not None else None,
            attempts=args.attempts,
        )
        print(f"{image.name}:{release_version(root)}@{digest}")
        if args.verify_pin:
            verify_pin(root, image, Path(args.out))
    return 0


def main(argv: list[str] | None = None, *, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "version"):
        sub.add_parser(name)
    sub.add_parser("release-check", help="no release while an exception entry is not signed")
    sub.add_parser("upstream", help="the tags of the pinned images with an entry, in the registry")
    sub.add_parser("tag").add_argument("tag")
    sub.add_parser("refs").add_argument(
        "--foreign", action="store_true", help="only the images not built here; never empty"
    )
    for name in ("pinned", "sign-ref"):
        sub.add_parser(name).add_argument("--image")
    p_pin = sub.add_parser("pin")
    p_pin.add_argument("--image")
    p_pin.add_argument("--digest", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--image")
    p_build.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_build.add_argument("--no-cache", action="store_true")
    p_build.add_argument("--verify-pin", action="store_true")
    p_build.add_argument("--cache", help="local layer cache folder, read and renewed")
    p_build.add_argument("--attempts", type=int, default=BUILD_ATTEMPTS)
    p_built = sub.add_parser("built", help="name:version@digest of the last build in --out")
    p_built.add_argument("--image")
    p_built.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_verify = sub.add_parser("verify-pin", help="the last build against the pin")
    p_verify.add_argument("--image")
    p_verify.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_packages = sub.add_parser(
        "packages", help="the Debian packages the apt step pins, in each built platform"
    )
    p_packages.add_argument("--image")
    p_packages.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    p_push = sub.add_parser("push", help=f"registry prefix from {PREFIX_VARIABLE}")
    p_push.add_argument("--image")
    p_push.add_argument("--out", default=str(REPO_ROOT / "dist" / "images"))
    try:
        return _run(parser.parse_args(argv), root)
    except ImageError as exc:
        print(f"release-images: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
