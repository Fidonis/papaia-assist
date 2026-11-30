"""Tool servers of the platform from its catalog `platform/services.json` (ADR 0032, F-ASS-23).

The core renders the catalog from the add-ons' declarations and mounts it
read-only; the kit's reader checks it (schema, `content_hash`) and keeps the
last valid state. Every entry of kind `mcp` that takes the token of a person
becomes one tool server here, named after its entry id. Its tools are the
entry's operations over `tools`: title, effect and data class come from the
catalog, never from what the server says of itself, and the pin of a release
covers the operation with the server's address and audience. Nothing is read
from a file of the assistant; a new entry appears within 60 s.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from typing import Any

import jsonschema
from papaia_kit.catalog import Catalog, Entry, ServicesReader, State, canonical_json
from papaia_kit.names import exchange_scope

from app.core.content import DataClass
from app.core.platform_tools import (
    MAX_PLANNER_NAME,
    MAX_SCHEMA,
    RESERVED,
    RESOURCE_PART,
    SERVER_NAME,
    TOOL_NAME,
    Operation,
    Server,
    effect_of,
    planner_name,
    suite_class,
)

GATE_CLIENT = "assist-gate"
LOG = logging.getLogger("assist.catalog")


def server_name(entry_id: str) -> str:
    """The planner's name of a server: the entry id with `.` and `_` as `-`."""
    return entry_id.replace(".", "-").replace("_", "-")


def _thaw(value: Any) -> Any:
    """The catalog holds immutable values; schemas are checked as plain JSON."""
    return json.loads(canonical_json(value))


def _texts(value: object, fallback: str) -> dict[str, str]:
    if isinstance(value, Mapping):
        return {lang: str(value.get(lang) or fallback)[:200] for lang in ("de", "en")}
    return {"de": fallback, "en": fallback}


def _offerable(server: str, op: Mapping[str, Any], schema: Mapping[str, Any]) -> bool:
    name = str(op["name"])
    if not TOOL_NAME.match(name) or len(planner_name(server, name)) > MAX_PLANNER_NAME:
        return False
    if schema.get("type") != "object" or len(json.dumps(schema)) > MAX_SCHEMA:
        return False
    try:
        jsonschema.Draft202012Validator.check_schema(dict(schema))
    except jsonschema.SchemaError:
        return False
    return True


def _operation(entry: Entry, server: str, op: Mapping[str, Any]) -> Operation:
    data = entry.data
    pinned = {"address": data.get("address"), "audience": data.get("audience"), "operation": op}
    schema = _thaw(op["input_schema"])
    return Operation(
        name=str(op["name"]),
        titles=_texts(op.get("title"), str(op["name"])),
        effect=effect_of(op.get("effect")),
        data_class=suite_class(op["data_class_max"]),
        input_schema=schema if isinstance(schema, dict) else {},
        pin="sha256:" + hashlib.sha256(canonical_json(pinned)).hexdigest(),
        offerable=isinstance(schema, dict) and _offerable(server, op, schema),
        resource=_resource(op.get("resource")),
        rights_check=str(op.get("rights_check") or "server"),
    )


def _resource(value: object) -> tuple[str, str]:
    """Kind and id field of the operation's resource; empty unless both are plain ids."""
    if not isinstance(value, Mapping):
        return ("", "")
    kind, field_ = value.get("type"), value.get("id_field")
    if not all(isinstance(v, str) and RESOURCE_PART.fullmatch(v) for v in (kind, field_)):
        return ("", "")
    return (str(kind), str(field_))


def _usable(entry: Entry, client: str) -> str:
    """Why an entry is no tool server of the assistant; empty when it is one."""
    data = entry.data
    if entry.kind != "mcp":
        return "kind"
    if "person" not in (data.get("identity") or ()):
        # Without a token of the person there is no call (ASS-29-A5).
        return "no person identity"
    azp = data.get("azp")
    if azp is not None and client not in azp:
        return "the gate is not an approved party"
    name = server_name(entry.id)
    if not SERVER_NAME.match(name) or name.split("-")[0] in RESERVED:
        return "name"
    try:
        exchange_scope(str(data.get("audience")))
    except (TypeError, ValueError):
        # The kit exchanges only for an audience of the naming register.
        return "audience"
    return ""


def servers_of(catalog: Catalog | None, *, client: str = GATE_CLIENT) -> tuple[Server, ...]:
    """The tool servers the catalog offers the assistant, sorted by name."""
    if catalog is None:
        return ()
    found: dict[str, list[Server]] = {}
    for entry in catalog.entries.values():
        why = _usable(entry, client)
        if why:
            if entry.kind == "mcp":
                LOG.info("catalog entry %s is no tool server of the assistant: %s", entry.id, why)
            continue
        name, data = server_name(entry.id), entry.data
        ops = tuple(
            _operation(entry, name, op)
            for op in data.get("operations") or ()
            if op.get("via") == "tools"
        )
        titles = _texts(data.get("title"), entry.id)
        found.setdefault(name, []).append(
            Server(
                name=name,
                title=titles["de"][:60],
                url=str(data["address"]),
                audience=str(data["audience"]),
                scope=exchange_scope(str(data["audience"])),
                data_class=max((o.data_class for o in ops), default=DataClass.PUBLIC),
                ca_file=str(data.get("ca") or ""),
                entry_id=entry.id,
                titles=titles,
                operations=ops,
                running=entry.state in (None, State.RUNNING),
            )
        )
    out = []
    for name, servers in sorted(found.items()):
        if len(servers) > 1:
            # Two entries would answer under one name: neither is taken.
            LOG.warning("catalog entries share the tool server name %s; none is used", name)
            continue
        out.append(servers[0])
    return tuple(out)


class CatalogDirectory:
    """The current tool servers: the reader's last valid catalog, mapped once per version."""

    def __init__(self, reader: ServicesReader, *, client: str = GATE_CLIENT) -> None:
        self.reader, self.client = reader, client
        self._seen: tuple[str, tuple[Server, ...]] = ("", ())

    def __call__(self) -> tuple[Server, ...]:
        catalog = self.reader.get()
        if catalog is None:
            return ()
        if self._seen[0] != catalog.digest:
            self._seen = (catalog.digest, servers_of(catalog, client=self.client))
        return self._seen[1]

    def listed(self, entry_id: str) -> bool | None:
        """Whether the valid catalog names the entry; None while there is no valid catalog.

        Asked of the catalog itself, not of the mapped servers: an entry that is
        named but cannot be used (a clash of names, a stopped add-on) is still
        installed (ASS-28-A6).
        """
        catalog = self.reader.get()
        if catalog is None:
            return None
        return catalog.entry(entry_id) is not None
