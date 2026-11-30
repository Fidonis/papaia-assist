"""Stand-in of the platform catalog `platform/services.json` as the core renders it.

Builds entries of kind `mcp` with operations, stamps each entry with its
`content_hash` (kit, RFC 8785) and writes the document where the reader of the
kit finds it. The values are synthetic.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from papaia_kit.catalog import content_hash

DOCS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["query"],
    "properties": {"query": {"type": "string", "maxLength": 200}},
}


def operation(  # noqa: PLR0913 - the fields of one operation
    name: str,
    *,
    title: str = "",
    effect: str = "read",
    schema: dict[str, Any] | None = None,
    data_class: str = "internal",
    via: str = "tools",
    resource: dict[str, str] | None = None,
) -> dict[str, Any]:
    op: dict[str, Any] = {
        "name": name,
        "version": 1,
        "title": {"de": title or name, "en": title or name},
        "via": via,
        "effect": effect,
        "retry": "safe" if effect == "read" else "at_most_once",
        "input_schema": schema if schema is not None else dict(DOCS_SCHEMA),
        "output_schema": {"type": "object"},
        "data_class_max": data_class,
        "rights_check": "server",
    }
    if resource is not None:
        op["resource"] = dict(resource)
    elif effect in ("write", "delete", "check"):
        op["resource"] = {"type": "document", "id_field": "document_id"}
    if via == "rest":
        op |= {"method": "GET", "path": "/items"}
    return op


def entry(  # noqa: PLR0913 - the fields of one entry
    entry_id: str,
    audience: str,
    *operations: dict[str, Any],
    title: str = "",
    state: str = "running",
    identity: tuple[str, ...] = ("person",),
    azp: tuple[str, ...] | None = None,
    kind: str = "mcp",
    ui: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": entry_id,
        "provider": entry_id.split(".", maxsplit=1)[0],
        "version": "1.0.0",
        "kind": kind,
        "state": state,
        "trust": "addon",
        "title": {"de": title or entry_id, "en": title or entry_id},
        "address": f"http://{entry_id.split('.', maxsplit=1)[0]}-mcp:8000/mcp",
        "audience": audience,
        "identity": list(identity),
        "standard_operations": ["describe_access", "check_access"],
        "operations": list(operations),
    }
    if azp is not None:
        out["azp"] = list(azp)
    if ui is not None:
        out["ui"] = [dict(u) for u in ui]
    out["content_hash"] = content_hash(out)
    return out


def surface(  # noqa: PLR0913 - the fields of one surface
    surface_id: str,
    public_url: str,
    *,
    targets: dict[str, str] | None = None,
    order: int = 100,
    title: str = "",
) -> dict[str, Any]:
    """A user interface surface (`ui[]`) with targets `{name: pattern}`."""
    out: dict[str, Any] = {
        "id": surface_id,
        "title": {"de": title or surface_id, "en": title or surface_id},
        "icon": "file",
        "order": order,
        "public_url": public_url,
        "visible_for_roles": [],
        "opens_in": "same_tab",
    }
    if targets:
        out["targets"] = {name: {"pattern": pattern} for name, pattern in targets.items()}
    return out


def document(*entries: dict[str, Any]) -> dict[str, Any]:
    return {
        "format": "papaia.platform-services/1",
        "generated_at": "2026-11-20T09:00:00Z",
        "addon_api": 7,
        "identity": {
            "issuer": "https://auth.example.org/realms/papaia",
            "token_endpoint_internal": "http://keycloak:8080/realms/papaia/protocol/openid-connect/token",
            "jwks_uri_internal": "http://keycloak:8080/realms/papaia/protocol/openid-connect/certs",
        },
        "models": [],
        "services": list(entries),
    }


def write(path: Path, *entries: dict[str, Any]) -> None:
    """Replace the file as the core does: a new file under the same name."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(document(*entries)), encoding="utf-8")
    tmp.replace(path)
