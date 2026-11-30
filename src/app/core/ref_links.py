"""The address of a linked source, from the platform catalog only (ASS-17-A3, F-ASS-15).

A reference names a catalog entry, the kind of resource and its id. Its
address is `public_url` of a running surface (`ui[]`) of that entry, or of
another entry of the same add-on, joined with the surface's target named
after the kind of resource (`targets.<resource_type>.pattern`, one
placeholder). The id fills that placeholder as one encoded path segment, so
the address never leaves the hosts and paths the catalog names. Without such a
target there is no link: the delivery shows the fixed notice instead.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from urllib.parse import quote

from papaia_kit.catalog import Catalog, Surface

from app.core.delivery import Ref

_PLACEHOLDER = re.compile(r"\{[a-z][a-z0-9_]{0,39}\}")


def _pattern(surface: Surface, kind: str) -> str | None:
    targets = surface.data.get("targets")
    target = targets.get(kind) if isinstance(targets, Mapping) else None
    pattern = target.get("pattern") if isinstance(target, Mapping) else None
    if not isinstance(pattern, str) or len(_PLACEHOLDER.findall(pattern)) != 1:
        return None
    return pattern


def _candidates(catalog: Catalog, entry_id: str) -> Iterable[Surface]:
    """Surfaces of the entry first, then those of other entries of the same add-on."""
    entry = catalog.entry(entry_id)
    if entry is None:
        return ()
    own = [s for s in catalog.surfaces if s.entry_id == entry_id]
    kin = [
        s
        for s in catalog.surfaces
        if s.entry_id != entry_id and _provider(catalog, s.entry_id) == entry.provider
    ]
    return [*sorted(own, key=_order), *sorted(kin, key=_order)]


def _order(surface: Surface) -> tuple[int, str]:
    return (surface.order, surface.id)


def _provider(catalog: Catalog, entry_id: str) -> str | None:
    entry = catalog.entry(entry_id)
    return entry.provider if entry is not None else None


def link_of(catalog: Catalog | None, ref: Ref) -> str | None:
    """The browser address of the referenced resource, or None when the catalog names none."""
    if catalog is None or set(ref.resource_id) <= {"."}:
        # "." and ".." would leave the target's path.
        return None
    for surface in _candidates(catalog, ref.catalog_id):
        if not surface.running:
            continue
        pattern = _pattern(surface, ref.resource_type)
        if pattern is None:
            continue
        before, after = _PLACEHOLDER.split(pattern)
        path = before + quote(ref.resource_id, safe="") + after
        return surface.public_url.rstrip("/") + path
    return None
