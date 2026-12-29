"""Tool servers of the platform for the assistant: pure rules (ADR 0032).

The platform catalog names the servers (`app.core.catalog_tools`); the
assistant adds none of its own (AR-13). A tool is what its description says
only until the organisation releases it: the release holds a pin over
everything the planner and the gate use, and a tool that differs from its pin
is not offered (AR-05). A tool carries the name of its server, so no server
can answer for another.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import jsonschema

from app.core.content import DataClass

# A server's name for the planner, from the id of its catalog entry.
SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
# Longest name the planner takes for a tool, `<server>__<tool>`.
MAX_PLANNER_NAME = 64
TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
# Names the assistant's own tools start with: a server must not look like one.
RESERVED = frozenset({"mail", "calendar", "workflow", "memory", "assist", "task", "chat"})
MAX_DESCRIPTION = 1000
MAX_TITLE = 200
MAX_SCHEMA = 8000
SEP = "__"
ALL, PERSONS = "all", "persons"
# The acting party of a listing for the pages, where no assistant acts.
PAGES = "assist-gate"
# Largest group room whose members are listed in the signed context (ADR 0036):
# above it the room counts only, and the server answers with public content.
MAX_LISTED_MEMBERS = 100
# Classes of the suite (papaia Studio and others) on the scale of Assist.
_SUITE_CLASSES = {
    "public": DataClass.PUBLIC,
    "internal": DataClass.INTERNAL,
    "partner_contact": DataClass.CONFIDENTIAL,
    "personal": DataClass.CONFIDENTIAL,
    "employee": DataClass.CONFIDENTIAL,
    "confidential": DataClass.CONFIDENTIAL,
    "special": DataClass.RESTRICTED,
    "professional_secret": DataClass.RESTRICTED,
    "restricted": DataClass.RESTRICTED,
}
_CONTRACT = "papaia/contract_digest"
# The effects of the catalog (contract V-03); `read` and `check` change nothing.
EFFECTS = frozenset({"read", "write", "send", "delete", "check"})
CHECK_ACCESS = "check_access"
# How the gate marks a released tool whose person has given no grant (ASS-29-A5).
GRANT_MISSING = "missing"
_CLASS = "papaia/data_class"


class CatalogueError(ValueError):
    pass


def effect_of(value: object) -> str:
    """The effect an operation declares; none or an unknown one counts as writing (ASS-30-A6)."""
    return value if isinstance(value, str) and value in EFFECTS else "write"


# The code a tool names when its server gave no list; empty when it did.
AWAY = re.compile(r"(ASSIST-[A-Z-]{1,60})?")


class ToolError(Exception):
    """A refusal on the way to a tool server, with its catalogue code.

    `cause` is the class of the failure below it for the log, such as
    `ConnectError`; never its text, which can hold an address or content.
    """

    def __init__(self, code: str, *, cause: str = "") -> None:
        super().__init__(code)
        self.code, self.cause = code, cause


@dataclass(frozen=True)
class Operation:
    """A tool as the catalog entry of its server describes it (contract V-03)."""

    name: str
    titles: Mapping[str, str]
    effect: str  # read, write, send, delete or check
    data_class: DataClass
    input_schema: Mapping[str, Any]
    # Over the operation, the server's address and audience: what was released.
    pin: str
    # The planner can be given it: a plain name and a bounded object schema.
    offerable: bool
    # The kind of resource and the input field that names it (contract V-03),
    # empty when the catalog names none: a read of it refers to that resource.
    resource: tuple[str, str] = ("", "")
    # How a group room learns what every member may see (contract V-03):
    # `server_and_check_access` declares procedure 2; anything else none.
    rights_check: str = "server"

    @property
    def reads(self) -> bool:
        return self.effect == "read"

    @property
    def checks(self) -> bool:
        """The standard operation `check_access` (V-05): allowed or not, no content."""
        return self.name == CHECK_ACCESS and self.effect == "check"

    @property
    def writes(self) -> bool:
        """Write, send or delete: called only after the person confirmed a card (ADR 0055)."""
        return self.effect not in ("read", "check")

    @property
    def usable(self) -> bool:
        """The planner can be given it: reading, or writing behind a card; never `check`."""
        return self.offerable and self.effect != "check"


@dataclass(frozen=True)
class Server:
    name: str
    title: str
    url: str
    audience: str
    scope: str
    data_class: DataClass
    ca_file: str = ""
    # The gate signs the context of the call (`X-Papaia-Assist-Context`, ADR 0036).
    context: bool = False
    # The server answers a group room for all its members (smallest common
    # denominator of the signed member list); such an answer may go into the room.
    group_answers: bool = False
    # Where the server prepares a private draft from a description (empty: none).
    drafts_url: str = ""
    # Described by an entry of the platform catalog: its tools, titles and
    # classes come from there, and its pins are the operations' pins.
    entry_id: str = ""
    titles: Mapping[str, str] = field(default_factory=dict, compare=False, hash=False)
    operations: tuple[Operation, ...] = ()
    running: bool = True

    def __post_init__(self) -> None:
        if (self.group_answers or self.drafts_url) and not self.context:
            # Without the signed context the server cannot know the room or the assistant.
            raise CatalogueError(f"server {self.name}: group_answers and drafts_url need context")
        if self.drafts_url and not self.drafts_url.startswith("https://"):
            raise CatalogueError(f"server {self.name}: the drafts address needs https")

    @property
    def from_catalog(self) -> bool:
        return bool(self.entry_id)

    def operation(self, tool: str) -> Operation | None:
        return next((o for o in self.operations if o.name == tool), None)

    @property
    def check_access(self) -> Operation | None:
        """`check_access` as the catalog entry names it; None when it offers none."""
        op = self.operation(CHECK_ACCESS)
        return op if self.from_catalog and op is not None and op.checks else None


def suite_class(value: object) -> DataClass:
    """A class of the suite on the scale of Assist; unknown counts as the highest."""
    return _SUITE_CLASSES.get(str(value).strip().lower(), DataClass.highest())


def meta_of(tool: Mapping[str, Any]) -> Mapping[str, Any]:
    meta = tool.get("_meta")
    return meta if isinstance(meta, Mapping) else {}


def tool_class(tool: Mapping[str, Any], server: Server) -> DataClass:
    """The class a tool states for itself (servers with context), else the server's."""
    if server.context and _CLASS in meta_of(tool):
        return suite_class(meta_of(tool)[_CLASS])
    return server.data_class


def pin_of(tool: Mapping[str, Any], *, contract: bool = False) -> str:
    """Fingerprint of what was released: name, texts, schema and the server's hints.

    With `contract` (servers with context, ADR 0036) a tool that names the
    digest of its contract is pinned by that digest instead of its texts: the
    texts follow the language of the person, the contract does not.
    """
    digest = meta_of(tool).get(_CONTRACT)
    if contract and isinstance(digest, str) and digest:
        kept = {
            "name": tool.get("name"),
            "inputSchema": tool.get("inputSchema"),
            "annotations": tool.get("annotations"),
            "contract": digest,
        }
    else:
        kept = {
            k: tool.get(k)
            for k in ("name", "title", "description", "inputSchema", "outputSchema", "annotations")
        }
    raw = json.dumps(kept, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def offerable(tool: Mapping[str, Any]) -> bool:
    """A tool the planner can be given: a plain name, a text, an object schema, all bounded."""
    name, text, schema = tool.get("name"), tool.get("description"), tool.get("inputSchema")
    if not isinstance(name, str) or not TOOL_NAME.match(name):
        return False
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_DESCRIPTION:
        return False
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        return False
    if len(json.dumps(schema)) > MAX_SCHEMA:
        return False
    try:
        jsonschema.Draft202012Validator.check_schema(dict(schema))
    except jsonschema.SchemaError:
        return False
    return True


def strict(schema: Mapping[str, Any]) -> dict[str, Any]:
    """The schema as the gate checks it: no field the server did not name."""
    return {"additionalProperties": False, **schema}


def reads_only_hint(tool: Mapping[str, Any]) -> bool:
    """What the server says about itself; the organisation decides, not this hint."""
    notes = tool.get("annotations")
    return isinstance(notes, Mapping) and notes.get("readOnlyHint") is True


def planner_name(server: str, tool: str) -> str:
    return f"{server}{SEP}{tool}"


def text_of(result: Mapping[str, Any], limit: int) -> tuple[str, bool]:
    """The text of a result and whether it was cut. Images, links and files are left out."""
    blocks = result.get("content")
    parts = [
        str(b.get("text") or "")
        for b in (blocks if isinstance(blocks, list) else [])
        if isinstance(b, Mapping) and b.get("type") == "text"
    ]
    text = "\n".join(p for p in parts if p)
    if not text and isinstance(result.get("structuredContent"), (dict, list)):
        text = "\n".join(_lines(result["structuredContent"], "", 0))
    elif text.startswith(("{", "[")):
        # Brackets nested a thousand deep exhaust the parser: such text stays as it is.
        with contextlib.suppress(ValueError, RecursionError):
            text = "\n".join(_lines(json.loads(text), "", 0)) or text
    return text[:limit], len(text) > limit


_DEPTH = 8


def _lines(value: Any, path: str, depth: int) -> list[str]:
    """JSON as lines of "path: value": a small reading model loses nested brackets."""
    if value is None or value in ("", [], {}):
        return []
    if isinstance(value, Mapping):
        if depth >= _DEPTH:
            return [f"{path}: …"]
        return [x for k, v in value.items() for x in _lines(v, f"{path} {k}".strip(), depth + 1)]
    if isinstance(value, list):
        if all(isinstance(v, (str, int, float)) and not isinstance(v, bool) for v in value):
            return [f"{path}: {', '.join(str(v) for v in value)}".lstrip(": ")]
        if depth >= _DEPTH:
            return [f"{path}: …"]
        return [
            x for i, v in enumerate(value, 1) for x in _lines(v, f"{path} {i}".strip(), depth + 1)
        ]
    return [f"{path}: {value}".removeprefix(": ")]


@dataclass(frozen=True)
class PlatformTool:
    """A released tool as the turn gets it from the gate."""

    server: str
    tool: str
    description: str
    schema: Mapping[str, Any]
    pin: str
    data_class: DataClass
    # The resource a call reads, from the catalog (`resource` of the operation):
    # its kind and the argument holding its id. Empty when the catalog names none.
    resource_type: str = ""
    resource_field: str = ""
    # The catalog's effect: anything but `read` is called only after a card (ADR 0055).
    effect: str = "read"
    # Titles of the operation and of its server in German and English, for the card.
    titles: Mapping[str, str] = field(default_factory=dict, compare=False, hash=False)
    server_titles: Mapping[str, str] = field(default_factory=dict, compare=False, hash=False)
    # Released for the person, but her grant at the gate is missing (ASS-29-A5):
    # the planner may name it, nothing is called, and she gets the card to grant it.
    grant_missing: bool = False
    # Released for the person, but its server gave no list of tools now: the code of
    # that failure. The planner may name the tool, nothing is called, and she reads why.
    unavailable: str = ""

    @property
    def name(self) -> str:
        return planner_name(self.server, self.tool)

    @property
    def writes(self) -> bool:
        return self.effect != "read"

    def resource_of(self, args: Mapping[str, Any]) -> str:
        """The id of the resource the call reads, or empty when it names none."""
        if not self.resource_type:
            return ""
        value = args.get(self.resource_field)
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            return ""
        rid = str(value)
        return rid if RESOURCE_PART.fullmatch(rid) else ""

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "server": self.server,
            "tool": self.tool,
            "description": self.description,
            "schema": dict(self.schema),
            "pin": self.pin,
            "data_class": self.data_class.name.lower(),
        }
        if self.resource_type:
            out["resource"] = {"type": self.resource_type, "id_field": self.resource_field}
        out["effect"] = self.effect
        if self.writes:
            out["titles"] = {"tool": dict(self.titles), "server": dict(self.server_titles)}
        if self.grant_missing:
            out["grant"] = GRANT_MISSING
        if self.unavailable:
            out["unavailable"] = self.unavailable
        return out

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> PlatformTool:
        kind, field_ = "", ""
        if "resource" in data:
            res = data["resource"]
            if (
                not isinstance(res, Mapping)
                or set(res) != {"type", "id_field"}
                or not all(isinstance(v, str) and RESOURCE_PART.fullmatch(v) for v in res.values())
            ):
                raise ValueError("a tool names its resource by type and id field")
            kind, field_ = str(res["type"]), str(res["id_field"])
        grant = data.get("grant", "")
        if grant not in ("", GRANT_MISSING):
            raise ValueError("a tool's grant is missing or not named")
        unavailable = data.get("unavailable", "")
        if not isinstance(unavailable, str) or not AWAY.fullmatch(unavailable):
            raise ValueError("a tool names why its server is away by a code")
        # A tool the gate hands on without an effect counts as writing (ASS-30-A6).
        effect = effect_of(data.get("effect"))
        titles = data.get("titles", {}) if effect != "read" else {}
        return cls(
            server=str(data["server"]),
            tool=str(data["tool"]),
            description=str(data["description"]),
            schema=dict(data["schema"]),
            pin=str(data["pin"]),
            data_class=DataClass.parse(str(data.get("data_class"))),
            resource_type=kind,
            resource_field=field_,
            effect="write" if effect == "check" else effect,
            titles=_titles(titles.get("tool") if isinstance(titles, Mapping) else None),
            server_titles=_titles(titles.get("server") if isinstance(titles, Mapping) else None),
            grant_missing=grant == GRANT_MISSING,
            unavailable=unavailable,
        )


def _titles(value: object) -> dict[str, str]:
    """German and English title, each 1 to 200 characters of plain text; else none."""
    if not isinstance(value, Mapping):
        return {}
    out = {}
    for lang in ("de", "en"):
        text = value.get(lang)
        if isinstance(text, str) and 0 < len(text) <= MAX_TITLE and text.isprintable():
            out[lang] = text
    return out


@dataclass(frozen=True)
class RoomContext:
    """The room of a call as the core states it to the gate (ADR 0036).

    `others` holds a person id, or a placeholder that matches no person, for
    every member besides the person and the assistant; `count` is the number
    of members including the person. The gate adds the person's own id from
    the person's token.
    """

    kind: str  # "direct" or "group"
    others: tuple[str, ...] = ()
    count: int = 1

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "others": list(self.others), "count": self.count}

    @classmethod
    def from_json(cls, data: object) -> RoomContext:
        if not isinstance(data, Mapping) or data.get("kind") not in ("direct", "group"):
            raise ValueError("room")
        others, count = data.get("others", []), data.get("count", 1)
        if (
            not isinstance(others, list)
            or not all(isinstance(o, str) and PERSON_ID.fullmatch(o) for o in others)
            or isinstance(count, bool)
            or not isinstance(count, int)
            or count < 1 + len(set(others))
        ):
            raise ValueError("room")
        if data["kind"] == "direct" and (others or count != 1):
            raise ValueError("room")
        return cls(str(data["kind"]), tuple(others), count)


# What an id of a resource or its kind may look like: printable, no white space.
RESOURCE_PART = re.compile(r"[!-~]{1,200}")
# What a person id may look like in the context (printable, no space or quote).
PERSON_ID = re.compile(r"[!#-~]{1,255}")


UNKNOWN_PREFIX = "assist-unknown:"


def placeholder(member: str) -> str:
    """A stable id for a member without a known person: it matches no person."""
    return UNKNOWN_PREFIX + hashlib.sha256(member.encode()).hexdigest()[:32]


def is_person(member: str) -> bool:
    """A person id, not the placeholder of a member without a known person."""
    return bool(PERSON_ID.fullmatch(member)) and not member.startswith(UNKNOWN_PREFIX)


def room_of(
    kind_direct: bool,
    members: tuple[str, ...],
    *,
    principal: str,
    own: str,
    persons: Mapping[str, str],
) -> RoomContext:
    """The room of a turn from the members the channel reported with the event.

    The list comes from the channel, never from what someone wrote. A member
    the installation cannot map to a person is listed with a placeholder, so
    a member is never left out to get a fuller answer.
    """
    if kind_direct:
        return RoomContext("direct")
    rest = sorted({m for m in members if m not in (principal, own)})
    others = tuple(dict.fromkeys(persons.get(m) or placeholder(m) for m in rest))
    return RoomContext("group", others, 1 + len(others))
