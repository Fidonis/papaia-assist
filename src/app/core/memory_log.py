"""The person's log of memory operations, and their audit rows (ASS-10, PLT-19; ADR 0051).

Every operation on a memory entry leaves two things behind, in the same
transaction as the operation itself:

- one line in the person's own log (`assist.memory_log`): operation, time,
  entry id and, for a refused attempt, the module role of whoever tried. The
  person reads it on the transparency page; the personal area of the
  platform reads the writes among them as the contract's activity. No line
  holds content, and nobody else reads it, the administration included.
- one `papaia.audit/1` row, written into the kit's outbox in assist-db and
  delivered to `papaia-audit` by assist-api. The row names the operation and
  the entry id, never the content.

Operations: `created` (stored from the conversation), `used` (sent to the
model in a step), `changed`, `exported`, `deleted` and `refused` (someone
else named an entry id of the person).
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from papaia_kit.audit import AUDIT_FORMAT
from papaia_kit.correlation import accept_correlation_id

CREATED, USED, CHANGED, EXPORTED, DELETED, REFUSED = (
    "created",
    "used",
    "changed",
    "exported",
    "deleted",
    "refused",
)
OPERATIONS = (CREATED, USED, CHANGED, EXPORTED, DELETED, REFUSED)
# Every entry of the person at once (delete all, erase the category, export).
ALL = "*"
ENTRY = re.compile(r"[0-9]{1,18}")
# Module roles named in a refused attempt; anything else is "none".
ROLES = ("assist-admin", "assist-member")
CATALOG_ID = "assist.workspace"
COLLECTION = "memory_entries"
LOG_MAX = 100

# Contract 2 "Activity" knows writes only; use, export and refusals stay on
# the module's own page (ADR 0051).
ACTIVITY_ACTIONS = {CREATED: "create", CHANGED: "update", DELETED: "delete"}


class MemoryLogError(ValueError):
    """A log line or audit row that does not have the closed shape."""


def _time(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def new_operation_id() -> str:
    return f"op-{secrets.token_hex(8)}"


def role_of(roles: frozenset[str]) -> str:
    """The module role named in a refused attempt: the administration before the member."""
    return next((r for r in ROLES if r in roles), "none")


@dataclass(frozen=True)
class Note:
    """One memory operation: the person's log line and the audit row, made together.

    `entry` is an entry id or `ALL`; the store fills it in for a new entry
    and the count for an operation on all entries, through `completed`.
    """

    operation: str
    entry: str
    count: int
    at: float
    correlation_id: str
    operation_id: str
    event: dict[str, Any]
    role: str = ""

    def __post_init__(self) -> None:
        if self.operation not in OPERATIONS:
            raise MemoryLogError("operation")
        if self.entry != ALL and not ENTRY.fullmatch(self.entry):
            raise MemoryLogError("entry")
        if isinstance(self.count, bool) or not 0 <= self.count <= 2**31 - 1:
            raise MemoryLogError("count")
        if (self.operation == REFUSED) != bool(self.role):
            raise MemoryLogError("role")
        if self.role and self.role != "none" and self.role not in ROLES:
            raise MemoryLogError("role")

    def completed(self, *, entry: str | None = None, count: int | None = None) -> Note:
        """The note with the id of a new entry or the count of an operation on all."""
        new_entry = self.entry if entry is None else entry
        new_count = self.count if count is None else count
        event = dict(self.event)
        if new_entry != ALL:
            event["object_ref"] = {"type": "memory_entry", "id": new_entry}
        if "detail" in event:
            event["detail"] = {**event["detail"], "count": new_count}
        return replace(self, entry=new_entry, count=new_count, event=event)

    def line(self) -> dict[str, Any]:
        """The person's log line (`assist.memory_log`), without the person."""
        return {
            "operation": self.operation,
            "entry": self.entry,
            "count": self.count,
            "role": self.role or None,
            "operation_id": self.operation_id,
            "correlation_id": self.correlation_id,
        }


def _row(  # noqa: PLR0913 - one audit row with its parts
    *,
    at: float,
    correlation_id: str,
    sub: str,
    identity: str,
    azp: str,
    operation: str,
    effect: str,
    entry: str,
    count: int,
    result: str = "allowed",
    error_code: str | None = None,
) -> dict[str, Any]:
    service = identity == "service"
    correlation_id = accept_correlation_id(correlation_id)
    row: dict[str, Any] = {
        "format": AUDIT_FORMAT,
        "time": _time(at),
        "writer": "papaia-assist/" + (azp if service else "assist-api"),
        "event": "operation",
        "role": "server",
        "correlation_id": correlation_id,
        "sub": sub,
        "identity_kind": identity,
        "service_account": azp if service else None,
        "azp": azp,
        "aud": None if service else "assist-api",
        "origin_azp": None,
        "origin_source": None,
        "catalog_id": CATALOG_ID,
        "operation": operation,
        "effect": effect,
        "data_class": "personal",
        "detail": {"objects": [COLLECTION], "count": count},
        "result": result,
    }
    if entry != ALL:
        row["object_ref"] = {"type": "memory_entry", "id": entry}
    if error_code is not None:
        row["error_code"] = error_code
    return row


# The person's own operation and its audit operation name and effect.
_PERSON = {
    CREATED: ("me_memory_create", "write"),
    CHANGED: ("me_memory_update", "write"),
    DELETED: ("me_memory_delete", "delete"),
    EXPORTED: ("me_data_export", "read"),
}
# Undoing a saved card: a deletion in the person's log, with a name of its own in the audit.
UNDONE = "undone"
# What assist-core does for the person in a step.
_SERVICE = {
    CREATED: ("memory_create", "write"),
    USED: ("memory_use", "read"),
    CHANGED: ("memory_correct", "write"),
    UNDONE: ("memory_undo", "delete"),
    # Deleted from the conversation after the person's yes on the card (ASS-08-A5).
    DELETED: ("memory_delete", "delete"),
}
_REFUSED = "me_memory_item"
# The audit operations whose row the transaction of the effect writes (ADR 0051). Every
# other one is written once it is done.
WITH_EFFECT = frozenset({_REFUSED, *(name for name, _ in (*_PERSON.values(), *_SERVICE.values()))})


def by_person(  # noqa: PLR0913 - the parts of one note
    operation: str,
    *,
    sub: str,
    azp: str,
    correlation_id: str,
    at: float,
    entry: str = ALL,
    count: int = 1,
    name: str | None = None,
) -> Note:
    """The person did it in the personal area (or her export)."""
    audit_name, effect = _PERSON[operation]
    event = _row(
        at=at,
        correlation_id=correlation_id,
        sub=sub,
        identity="person",
        azp=azp,
        operation=name or audit_name,
        effect=effect,
        entry=entry,
        count=count,
    )
    return Note(operation, entry, count, at, event["correlation_id"], new_operation_id(), event)


def by_service(
    operation: str,
    *,
    person: str,
    service: str,
    correlation_id: str,
    at: float,
    entry: str = ALL,
) -> Note:
    """assist-core stored or used an entry in a step of the person.

    The row names the person as `sub` and the service as the acting account.
    """
    name, effect = _SERVICE[operation]
    event = _row(
        at=at,
        correlation_id=correlation_id,
        sub=person,
        identity="service",
        azp=service,
        operation=name,
        effect=effect,
        entry=entry,
        count=1,
    )
    logged = DELETED if operation == UNDONE else operation
    return Note(logged, entry, 1, at, event["correlation_id"], new_operation_id(), event)


def refused(
    *, sub: str, roles: frozenset[str], azp: str, correlation_id: str, at: float, entry: str
) -> Note:
    """Someone named an entry id that is not theirs: one denied row (ASS-10-A2).

    The line goes to the log of the entry's owner, if the entry exists; the
    caller never learns whose it is or whether it exists.
    """
    event = _row(
        at=at,
        correlation_id=correlation_id,
        sub=sub,
        identity="person",
        azp=azp,
        operation=_REFUSED,
        effect="read",
        entry=entry,
        count=0,
        result="denied",
        error_code="ASSIST-API-NOT-FOUND",
    )
    return Note(
        REFUSED,
        entry,
        0,
        at,
        event["correlation_id"],
        new_operation_id(),
        event,
        role=role_of(roles),
    )


@dataclass(frozen=True)
class LogLine:
    """One line of the person's log as she reads it."""

    at: float
    operation: str
    entry: str
    count: int
    role: str | None
    operation_id: str
    correlation_id: str

    def activity(self) -> dict[str, Any] | None:
        """The line as an entry of contract 2 "Activity", or None for use, export, refusal."""
        action = ACTIVITY_ACTIONS.get(self.operation)
        if action is None:
            return None
        if self.operation == DELETED and self.entry == ALL:
            action = "delete_all"
        return {
            "time": datetime.fromtimestamp(self.at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "operation_id": self.operation_id,
            "group": COLLECTION,
            "action": action,
            "correlation_id": self.correlation_id,
        }
