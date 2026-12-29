"""`papaia.audit/1` rows of the assistant's services (security 2.1, KIT-005).

The kit's check chain hands one row to this sink for every refused request;
assist-api adds one row when the identity provider ends a session, and
assist-gate one row for every change of a release of a tool server. Each row
gets the format, the time, the writer and a gapless `source_seq`, and goes to
the logger `papaia.audit` as one JSON line, which `app.logs` writes to the
container log. The rows that `for_papaia_audit` names go to papaia-audit too,
through the outbox (`store`, ADR 0051). assist-gate also writes one row, as the
caller, for every writing call of a tool server the person confirmed.
A row never holds a token or any part of one; allowed rows are checked
against the schema before they leave.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from papaia_kit.audit import AUDIT_FORMAT, AuditEventError, validate_event

from app.core.memory_log import WITH_EFFECT
from app.core.room_checks import LIMIT_CODE
from app.models.routes import ROUTE_CLASS_CODE

WRITER = "papaia-assist/assist-api"
GATE_WRITER = "papaia-assist/assist-gate"
API_CLIENT = "assist-api"
GATE_CLIENT = "assist-gate"
CORE_CLIENT = "assist-core"
CATALOG_ID = "assist.workspace"
_audit_log = logging.getLogger("papaia.audit")


def _emit_json(row: dict[str, Any]) -> None:
    _audit_log.info(json.dumps(row, sort_keys=True, separators=(",", ":")))


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def for_papaia_audit(row: Mapping[str, Any]) -> bool:
    """Whether a row goes to papaia-audit through the outbox, besides the log.

    Not a memory operation whose transaction wrote the row already. Not a request
    the check chain refused (`operation: request`): anybody can cause those without
    a sign-in and would fill the store.
    """
    return row.get("operation") not in {*WITH_EFFECT, "request"}


class AuditLog:
    """Sink for `CheckChain(audit=...)` and the module's own rows."""

    def __init__(
        self,
        *,
        writer: str = WRITER,
        emit: Callable[[dict[str, Any]], None] = _emit_json,
        now: Callable[[], str] = _now,
        store: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._writer, self._emit, self._now, self._store = writer, emit, now, store
        self._seq = 0
        self._lock = threading.Lock()

    def __call__(self, row: Mapping[str, Any]) -> None:
        with self._lock:
            self._seq += 1
            full = {
                **row,
                "format": AUDIT_FORMAT,
                "time": row.get("time") or self._now(),
                "writer": self._writer,
                "source_seq": self._seq,
            }
            if full.get("result") == "allowed":
                validate_event(full)
            self._emit(full)
            if self._store is not None and for_papaia_audit(full):
                self._store(full)

    def person_operation(  # noqa: PLR0913 - one row with its parts
        self,
        *,
        sub: str,
        correlation_id: str,
        client: str,
        operation: str,
        effect: str,
        objects: list[str] | None = None,
        count: int | None = None,
        object_ref: dict[str, str] | None = None,
        aud: str = "assist-api",
    ) -> None:
        """The person changed or deleted her own data (one row per write, ADR 0040).

        The row names the operation and, from the personal area, the group with
        the changed keys and the count (ADR 0043), never what was written or deleted.
        """
        extra: dict[str, Any] = {}
        if objects is not None:
            extra["detail"] = {"objects": objects, "count": count or 0}
        if object_ref is not None:
            extra["object_ref"] = object_ref
        self(
            {
                **extra,
                "event": "operation",
                "role": "server",
                "correlation_id": correlation_id,
                "sub": sub,
                "identity_kind": "person",
                "service_account": None,
                "azp": client,
                "aud": aud,
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": operation,
                "effect": effect,
                "result": "allowed",
            }
        )

    def channel_test(
        self, *, sub: str, correlation_id: str, client: str, refused: str | None = None
    ) -> None:
        """One row per test message My area asked for (F-ASS-15, MF-12): outcome, never text.

        A posted card names the conversation's table and one line; a refused
        call (no member, a body, a stop, the limit) carries the error code.
        """
        row: dict[str, Any] = {
            "event": "operation",
            "role": "server",
            "correlation_id": correlation_id,
            "sub": sub,
            "identity_kind": "person",
            "service_account": None,
            "azp": client,
            "aud": API_CLIENT,
            "origin_azp": None,
            "origin_source": None,
            "catalog_id": CATALOG_ID,
            "operation": "channel.test",
            "effect": "send",
            "result": "denied" if refused else "allowed",
        }
        if refused:
            row["error_code"] = refused
        else:
            row["detail"] = {"objects": ["web_chat_lines"], "count": 1}
        self(row)

    def review(  # noqa: PLR0913 - one row with its parts
        self,
        *,
        sub: str,
        correlation_id: str,
        operation: str,
        task: str | None,
        detail: dict[str, Any] | None = None,
        refused: str | None = None,
    ) -> None:
        """A person proposed a change of shared content or decided its review (SE-23).

        The row names the task, never the content. A refused decision carries the
        error code; an approval of the own proposal while four eyes are off
        carries `selbstfreigabe: true` (OPS-18).
        """
        row: dict[str, Any] = {
            "event": "operation",
            "role": "server",
            "correlation_id": correlation_id,
            "sub": sub,
            "identity_kind": "person",
            "service_account": None,
            "azp": API_CLIENT,
            "aud": API_CLIENT,
            "origin_azp": None,
            "origin_source": None,
            "catalog_id": CATALOG_ID,
            "operation": operation,
            "effect": "write",
            "object_ref": {"type": "review_task", "id": task} if task else None,
            "result": "denied" if refused else "allowed",
        }
        if refused:
            row["error_code"] = refused
        if detail:
            row["detail"] = detail
        self(row)

    def frame_setting(self, *, sub: str, correlation_id: str, setting: str) -> None:
        """The person changed a setting of the frame (sidebar, appearance, language).

        The row names the setting, never the value chosen (ADR 0045).
        """
        self.person_operation(
            sub=sub,
            correlation_id=correlation_id,
            client="assist-api",
            operation=f"frame_{setting}",
            effect="write",
        )

    def delivery(self, *, sub: str, correlation_id: str, service: str, operation: str) -> None:
        """A service delivered something to the person (one row per line, ADR 0041).

        `sub` is the person the line is for; the service acts for her and names
        itself. The row names the operation, never what was delivered.
        """
        self(
            {
                "event": "operation",
                "role": "server",
                "correlation_id": correlation_id,
                "sub": sub,
                "identity_kind": "service",
                "service_account": service,
                "azp": service,
                "aud": "assist-api",
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": operation,
                "effect": "send",
                "result": "allowed",
            }
        )

    def person_registered(self, *, sub: str, correlation_id: str, service: str) -> None:
        """A notice entered a person of the identity provider in the register (ASS-03).

        `sub` is the person entered; the sending service acts for her and names
        itself. The row names the operation, never anything of the notice.
        """
        self(
            {
                "event": "operation",
                "role": "server",
                "correlation_id": correlation_id,
                "sub": sub,
                "identity_kind": "service",
                "service_account": service,
                "azp": service,
                "aud": "assist-api",
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": "person_register",
                "effect": "write",
                "object_ref": {"type": "person", "id": sub},
                "result": "allowed",
            }
        )

    def service_operation(
        self,
        *,
        account: str,
        correlation_id: str,
        operation: str,
        effect: str,
        person: str,
        objects: list[str],
        count: int,
    ) -> None:
        """A service of the module wrote or deleted on its own, such as the retention run.

        The row names the person as the object, the tables and a count; never content.
        """
        self(
            {
                "event": "operation",
                "role": "server",
                "correlation_id": correlation_id,
                "sub": account,
                "identity_kind": "service",
                "service_account": account,
                "azp": account,
                "aud": None,
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": operation,
                "effect": effect,
                "object_ref": {"type": "person", "id": person},
                "detail": {"objects": objects, "count": count},
                "result": "allowed",
            }
        )

    def event_refused(self, *, account: str, correlation_id: str, code: str) -> None:
        """A service dropped a conversation event it could not take as a person's (ASS-01).

        The row names the service and the code; never the person the event
        claims, the room or the text.
        """
        self(
            {
                "event": "operation",
                "role": "server",
                "correlation_id": correlation_id,
                "sub": account,
                "identity_kind": "service",
                "service_account": account,
                "azp": account,
                "aud": None,
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": "conversation_event",
                "effect": "read",
                "error_code": code,
                "result": "denied",
            }
        )

    def sessions_purged(self, *, correlation_id: str, count: int) -> None:
        """assist-api deleted page sessions that ended or no longer open (ADR 0061).

        The row names the table and the count; the rows hold digests only, so it
        names no person.
        """
        self(
            {
                "event": "operation",
                "role": "server",
                "correlation_id": correlation_id,
                "sub": API_CLIENT,
                "identity_kind": "service",
                "service_account": API_CLIENT,
                "azp": API_CLIENT,
                "aud": None,
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": "session_purge",
                "effect": "delete",
                "detail": {"objects": ["web_sessions"], "count": count},
                "result": "allowed",
            }
        )

    def session_ended(self, *, sub: str, correlation_id: str, client: str) -> None:
        """The identity provider ended a session of the person (back-channel logout)."""
        self(
            {
                "event": "operation",
                "role": "server",
                "correlation_id": correlation_id,
                "sub": sub,
                "identity_kind": "person",
                "service_account": None,
                "azp": client,
                "aud": client,
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": "session_end",
                "effect": "delete",
                "result": "allowed",
            }
        )

    def operation(  # noqa: PLR0913 - one row with its parts
        self,
        *,
        sub: str,
        operation: str,
        effect: str,
        catalog_id: str | None,
        correlation_id: str,
        refused: str | None = None,
    ) -> None:
        """A person changed something through the module (a release, a switch, a stop).

        The person's token was checked by assist-api, which hands the change on.
        `refused`: the code of a refusal; the row is then `denied`.
        """
        extra = {"error_code": refused} if refused else {}
        self(
            {
                **extra,
                "event": "operation",
                "role": "server",
                "correlation_id": correlation_id,
                "sub": sub,
                "identity_kind": "person",
                "service_account": None,
                "azp": API_CLIENT,
                "aud": API_CLIENT,
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": catalog_id or CATALOG_ID,
                "operation": operation,
                "effect": effect,
                "result": "denied" if refused else "allowed",
            }
        )

    def model_route_closed(  # noqa: PLR0913 - one row with its parts
        self,
        *,
        sub: str | None,
        correlation_id: str,
        alias: str,
        catalog_class: str,
        env_class: str,
        room_class: str,
        reason: str,
    ) -> None:
        """A turn refused because the model route has no valid class (ASS-36-A1).

        Written by assist-core, as the caller that did not call the model. The
        row names the alias, the class the platform catalog gives it (`none`
        when it gives none that counts), the operator's class, the room's class
        and the fixed reason, never content of the turn and never a value read
        from the catalog that is no class of the scale.
        """
        self(
            {
                "event": "operation",
                "role": "caller",
                "correlation_id": correlation_id,
                "sub": sub,
                "identity_kind": "person" if sub else None,
                "service_account": None,
                "azp": CORE_CLIENT,
                "aud": None,
                "origin_azp": None,
                "origin_source": None,
                "catalog_id": CATALOG_ID,
                "operation": "model_call",
                "effect": "send",
                "object_ref": {"type": "model_route", "id": alias},
                "detail": {
                    "objects": [
                        f"catalog_class.{catalog_class or 'none'}",
                        f"env_class.{env_class}",
                        f"room_class.{room_class}",
                        f"reason.{reason}",
                    ]
                },
                "result": "denied",
                "error_code": ROUTE_CLASS_CODE,
            }
        )

    def room_check(  # noqa: PLR0913 - one row with its parts
        self,
        *,
        sub: str,
        correlation_id: str,
        room: str,
        members: int,
        calls: int,
        limited: bool,
    ) -> None:
        """The rights checks of one group-room question (ASS-22-A11, ASS-22-A13).

        Written by assist-core for the person who asked; the gate made the
        calls. `detail.count` is the number of members checked, `detail.rows`
        the number of `check_access` calls; the tool servers' rows carry the
        same correlation id with `purpose: rights_check`. When the limit per
        room and minute applied, the row is `denied` with its code. No id of
        another member, no resource, no token.
        """
        row: dict[str, Any] = {
            "event": "operation",
            "role": "caller",
            "correlation_id": correlation_id,
            "sub": sub,
            "identity_kind": "person",
            "service_account": None,
            "azp": GATE_CLIENT,
            "aud": None,
            "origin_azp": None,
            "origin_source": None,
            "catalog_id": CATALOG_ID,
            "operation": "room_rights_check",
            "effect": "check",
            "object_ref": {"type": "room", "id": room},
            "detail": {"count": members, "rows": calls},
            "result": "denied" if limited else "allowed",
        }
        if limited:
            row["error_code"] = LIMIT_CODE
        self(row)

    def tool_write(  # noqa: PLR0913 - one row with its parts
        self,
        *,
        sub: str,
        correlation_id: str,
        catalog_id: str | None,
        aud: str | None,
        operation: str,
        effect: str,
        object_ref: dict[str, str] | None,
        refused: str | None,
    ) -> None:
        """A writing call of a tool server the person confirmed on a card (ADR 0055).

        The gate is the caller with the person's token; the server writes its own
        row with the same correlation id. The row names the operation and the
        target's kind and id, never a value, a title or a token. An operation
        name or a target id the format does not take is left out, not changed.
        """
        name = operation.lower().replace("-", "_")
        row: dict[str, Any] = {
            "event": "operation",
            "role": "caller",
            "correlation_id": correlation_id,
            "sub": sub,
            "identity_kind": "person",
            "service_account": None,
            "azp": GATE_CLIENT,
            "aud": aud,
            "origin_azp": None,
            "origin_source": None,
            "catalog_id": catalog_id or CATALOG_ID,
            "operation": name if _fits({"operation": name}) else "tool_write",
            "effect": effect,
            "object_ref": object_ref if object_ref and _fits({"object_ref": object_ref}) else None,
            "result": "denied" if refused else "allowed",
        }
        if refused:
            row["error_code"] = refused
        self(row)


def _fits(part: dict[str, Any]) -> bool:
    """Whether one field of a row passes the format, checked on a sample row."""
    sample = {
        "format": AUDIT_FORMAT,
        "time": "2026-01-01T00:00:00.000Z",
        "writer": GATE_WRITER,
        "source_seq": 1,
        "correlation_id": "c-1",
        "event": "operation",
        "role": "caller",
        "sub": "s",
        "identity_kind": "person",
        "service_account": None,
        "azp": GATE_CLIENT,
        "catalog_id": CATALOG_ID,
        "operation": "tool_write",
        "effect": "write",
        "result": "allowed",
        **part,
    }
    try:
        validate_event(sample)
    except (AuditEventError, ValueError):  # ValueError: text no encoding takes
        return False
    return True
