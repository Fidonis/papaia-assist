"""What the grant page needs from the platform catalog `services.json` (oberflaeche 2.5, E-22).

Two things, and nothing else is taken from the file:

* the return address of a `from` / `return_to` value
  (`<module>:<target>:<key>`), resolved only against `public_url` and the
  target patterns the catalog names, so it never leaves the platform hosts;
* the delegation lifetime in effect (`delegations.idle_days`,
  `delegations.max_days`), else the default of the security profile
  (90 / 180 days, `kritis` 7 / 30). Receipts are computed from it, never from
  a number of this code.

The rules are those of the kit's `resolve_from`, `delegation_url` and
`resolve_lifetime` and are held to the shared vectors in
`tests/data/from_vectors.json`. The vendored kit 0.1.0 does not carry them
yet and its reader refuses the `delegations` block, so the file is read here
under the same limits (1 MiB, strict UTF-8 and JSON, no duplicate member,
64 levels); every field used is checked before use. A file that breaks a
rule is refused as a whole and the last good one stays in use.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

MAX_BYTES = 1024 * 1024
MAX_DEPTH = 64
MAX_FROM_LENGTH = 256
DAYS_LIMIT = 365
DELEGATION_TARGET = "delegation"
ADMIN_TARGET = "admin"
# Defaults of the security profiles (sicherheit 1.10, E-22): (idle, max), also the upper bound
# under kritis.
DEFAULTS = {"standard": (90, 180), "kritis": (7, 30)}

_FROM = re.compile(
    r"(?P<module>[a-z0-9][a-z0-9._-]{0,127})"
    r":(?P<target>[a-z][a-z0-9_]{0,39})"
    r":(?P<key>[A-Za-z0-9~-]{1,74})"
)
_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
_VERSION = re.compile(r"[1-9][0-9]{0,8}")
_PLACEHOLDER = re.compile(r"\{[a-z][a-z0-9_]{0,39}\}")
# "/" or non-empty segments: "//host" is never an own path.
_PATTERN = re.compile(r"/|(?:/(?:[A-Za-z0-9_~-][A-Za-z0-9._~-]*|\{[a-z][a-z0-9_]{0,39}\}))+")
_PUBLIC_URL = re.compile(r"https?://[a-z0-9.-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]*)?")
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")
_TARGET_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")


class CatalogError(ValueError):
    """The file breaks a rule; the message names the place, never a value."""


@dataclass(frozen=True)
class DelegationLifetime:
    idle_days: int
    max_days: int


@dataclass(frozen=True)
class Surface:
    id: str
    public_url: str
    running: bool
    targets: Mapping[str, str]
    admin_url: str | None


@dataclass(frozen=True)
class ReturnTarget:
    module: str
    target: str
    url: str
    running: bool


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise CatalogError("file: duplicate member name")
        out[key] = value
    return out


def _constant(_: str) -> Any:
    raise CatalogError("file: not a JSON number")


def _depth(value: Any, level: int = 1) -> None:
    if level > MAX_DEPTH:
        raise CatalogError("file: nesting too deep")
    children = (
        value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    )
    for child in children:
        _depth(child, level + 1)


def _days(block: Mapping[str, Any], name: str, default: int, bound: int) -> int:
    value = block.get(name, default)
    # bool is an int; True must not count as one day.
    if type(value) is not int or not 1 <= value <= bound:
        raise CatalogError(f"delegations/{name}: outside 1 to {bound}")
    return value


def _lifetime(document: Mapping[str, Any]) -> DelegationLifetime:
    profile = document.get("security_profile", "standard")
    if profile not in DEFAULTS:
        raise CatalogError("security_profile: unknown")
    idle, most = DEFAULTS[profile]
    block = document.get("delegations", {})
    if not isinstance(block, dict) or set(block) - {"idle_days", "max_days"}:
        raise CatalogError("delegations: not an object of idle_days and max_days")
    kritis = profile == "kritis"
    life = DelegationLifetime(
        idle_days=_days(block, "idle_days", idle, idle if kritis else DAYS_LIMIT),
        max_days=_days(block, "max_days", most, most if kritis else DAYS_LIMIT),
    )
    if life.idle_days > life.max_days:
        raise CatalogError("delegations/idle_days: greater than max_days")
    return life


def _surface(service: Mapping[str, Any], ui: Any, where: str) -> Surface:
    if not isinstance(ui, dict):
        raise CatalogError(f"{where}: not an object")
    sid, url = ui.get("id"), ui.get("public_url")
    if not isinstance(sid, str) or not _NAME.fullmatch(sid):
        raise CatalogError(f"{where}/id: not an identifier")
    if not isinstance(url, str) or not _PUBLIC_URL.fullmatch(url):
        raise CatalogError(f"{where}/public_url: not an address of a platform host")
    targets: dict[str, str] = {}
    raw = ui.get("targets") or {}
    if not isinstance(raw, dict):
        raise CatalogError(f"{where}/targets: not an object")
    for name, target in raw.items():
        pattern = target.get("pattern") if isinstance(target, dict) else None
        if not _TARGET_NAME.fullmatch(name) or not isinstance(pattern, str):
            raise CatalogError(f"{where}/targets: not a target")
        if not _PATTERN.fullmatch(pattern):
            raise CatalogError(f"{where}/targets/{name}/pattern: not an own path")
        targets[name] = pattern
    admin = ui.get("admin_url")
    if admin is not None and (not isinstance(admin, str) or not _PATTERN.fullmatch(admin)):
        raise CatalogError(f"{where}/admin_url: not an own path")
    return Surface(sid, url, service.get("state") == "running", targets, admin)


@dataclass(frozen=True)
class PlatformCatalog:
    surfaces: Mapping[str, Surface]
    lifetime: DelegationLifetime

    @classmethod
    def parse(cls, data: bytes) -> PlatformCatalog:
        if len(data) > MAX_BYTES:
            raise CatalogError("file: larger than 1 MiB")
        try:
            document = json.loads(
                data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_constant
            )
        except UnicodeDecodeError:
            raise CatalogError("file: not UTF-8") from None
        except (json.JSONDecodeError, RecursionError):
            raise CatalogError("file: not JSON") from None
        _depth(document)
        if not isinstance(document, dict) or not isinstance(document.get("services"), list):
            raise CatalogError("services: missing")
        surfaces: dict[str, Surface] = {}
        for i, service in enumerate(document["services"]):
            uis = service.get("ui", []) if isinstance(service, dict) else None
            if not isinstance(uis, list):
                raise CatalogError(f"services/{i}/ui: not a list")
            for j, ui in enumerate(uis):
                s = _surface(service, ui, f"services/{i}/ui/{j}")
                if s.id in surfaces:
                    raise CatalogError(f"services/{i}/ui/{j}/id: not unique")
                surfaces[s.id] = s
        return cls(surfaces, _lifetime(document))

    def resolve_from(self, value: object) -> ReturnTarget | None:
        """The address a return value stands for, or None: discarded without a message."""
        if not isinstance(value, str) or len(value) > MAX_FROM_LENGTH:
            return None
        m = _FROM.fullmatch(value)
        surface = self.surfaces.get(m["module"]) if m else None
        if m is None or surface is None:
            return None
        pattern = surface.targets.get(m["target"])
        if pattern is None and m["target"] == ADMIN_TARGET:
            pattern = surface.admin_url
        if pattern is None:
            return None
        values = _key_values(m["key"], len(_PLACEHOLDER.findall(pattern)))
        if values is None:
            return None
        filled = iter(values)
        path = _PLACEHOLDER.sub(lambda _: next(filled), pattern)
        url = surface.public_url.rstrip("/") + path
        return ReturnTarget(surface.id, m["target"], url, surface.running)

    def delegation_url(self, holder: str, return_to: object) -> str | None:
        """The grant page of `holder` with `return_to`, or None when either does not resolve."""
        if self.resolve_from(return_to) is None:
            return None
        surface = self.surfaces.get(holder)
        pattern = surface.targets.get(DELEGATION_TARGET) if surface else None
        if surface is None or pattern is None or _PLACEHOLDER.search(pattern):
            return None
        base = surface.public_url.rstrip("/") + pattern
        return f"{base}?return_to={quote(str(return_to), safe=':~-')}"


def _key_values(key: str, placeholders: int) -> tuple[str, ...] | None:
    if placeholders == 0:
        return () if key == "-" else None
    if placeholders == 1:
        return (key,) if key != "-" and _ID.fullmatch(key) else None
    if placeholders == 2:  # noqa: PLR2004 - <id>~<version>
        ident, sep, version = key.partition("~")
        if sep and ident != "-" and _ID.fullmatch(ident) and _VERSION.fullmatch(version):
            return (ident, version)
    return None


class CatalogFile:
    """Last good catalog of a file the core replaces; read again when its stamp changes."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._stamp: tuple[int, int, int] | None = None
        self._current: PlatformCatalog | None = None
        self._lock = threading.Lock()

    def get(self) -> PlatformCatalog | None:
        with self._lock:
            try:
                st = self.path.stat()
            except OSError:
                return self._current
            stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
            if stamp != self._stamp:
                self._stamp = stamp
                try:
                    with self.path.open("rb") as fh:
                        self._current = PlatformCatalog.parse(fh.read(MAX_BYTES + 1))
                except (OSError, CatalogError):
                    pass  # the last good catalog stays in use
            return self._current
