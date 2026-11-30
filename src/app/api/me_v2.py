"""Module API of the personal area, contract version 2 (D-08; ASS-08, ASS-09, PLT-57; ADR 0043).

The personal area of the platform reads the settings groups and the memory
of the person here, corrects and deletes entries, and offers the summary, the
export and the deletion of whole categories. The routes answer only for the
person of the token; no parameter names anyone else. Every write needs an
`Idempotency-Key`; a repeat answers the first answer again and does nothing a
second time. Every write writes one `papaia.audit/1` row without content.

Every operation on the memory also writes a line into the person's log, in
the transaction of the operation (ADR 0051). An entry id of another person
is answered like a missing one; the attempt goes into the log of the person
whose id it is, with the role of the caller, and a denied audit row is
written. The writes of the log are the contract's "Activity".

The memory is the one the turns of assist-core read (`Shared`), so a
deletion is gone for the next turn at once. Settings go through
`Installation.change_settings` like every other change (ADR 0035).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from papaia_kit.erasure import JournalError

from app.api import me_reminders as mr
from app.api import personal
from app.api.auth import Caller
from app.api.state import Installation, SettingsError
from app.core import memory_log as ml
from app.core import personal_settings as ps
from app.core import reminders as rem
from app.core import usage
from app.core.memory import ACTIVE, MemoryEntry, blocked_topic
from app.core.retention import CHAT_LINES_KEPT
from app.ops.erasure import PERSON_REQUEST

BASE = "/api/v2/me"
CONTRACT = 2
MODULE = "papaia-assist"
MEMBER = "assist-member"
COLLECTION = "memory_entries"
TEXT_MAX = 2000
LIMIT_DEFAULT, LIMIT_MAX = 20, 100
QUERY_MIN, QUERY_MAX = 2, 64
# The contract keeps an idempotency key for at least 24 hours.
KEY_TTL_S = 24 * 3600
KEY_FORM = re.compile(r'"?([A-Za-z0-9-]{1,64})"?')
PAGE_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,256}")
NO_STORE = {"Cache-Control": "no-store"}
PROBLEM = "application/problem+json"
CORRELATION = re.compile(r"[A-Za-z0-9-]{1,64}")

# Fields of an entry: what the person may write, and what she only reads.
EDITABLE = ("text",)
READ_ONLY = ("origin", "label", "status", "expires")

# Contract code of each module code that ends a request of the area.
CONTRACT_CODES = {
    "ASSIST-API-UNAUTHENTICATED": "unauthorized",
    "ASSIST-API-FORBIDDEN": "forbidden",
}


@dataclass(frozen=True)
class Periods:
    """The retention settings the installation runs with, as the summary names them."""

    memory_days: int
    leaver_days: int
    reminders_keep_days: int
    chat_lines: int = CHAT_LINES_KEPT

    @classmethod
    def of(cls, state: Installation) -> Periods:
        return cls(
            memory_days=state.memory.policy.max_days,
            leaver_days=state.leaver_policy.delete_after_days,
            reminders_keep_days=state.reminders_keep_days,
        )

    def leaver(self) -> dict[str, str]:
        """What happens with the deactivation of the account (`ASSIST_LEAVER_DELETE_DAYS`)."""
        if self.leaver_days == 0:
            return {
                "de": "mit der Deaktivierung Ihres Kontos sofort gelöscht",
                "en": "deleted at once when your account is deactivated",
            }
        return {
            "de": f"nach der Deaktivierung Ihres Kontos noch {_days_de(self.leaver_days)}",
            "en": f"after your account is deactivated, {_days_en(self.leaver_days)} more",
        }


def _days_de(n: int) -> str:
    return "1 Tag" if n == 1 else f"{n} Tage"


def _days_en(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def _memory_kept(p: Periods) -> dict[str, str]:
    left = p.leaver()
    return {
        "de": "Bis Sie den Eintrag löschen, höchstens "
        f"{_days_de(p.memory_days)} ab dem Anlegen; {left['de']}.",
        "en": "Until you delete the entry, at most "
        f"{_days_en(p.memory_days)} from its creation; {left['en']}.",
    }


def _reminders_kept(p: Periods) -> dict[str, str]:
    left = p.leaver()
    return {
        "de": "Bis Sie die Erinnerung löschen; erledigte und abgesagte noch "
        f"{_days_de(p.reminders_keep_days)}; {left['de']}.",
        "en": "Until you delete the reminder; done and cancelled ones "
        f"{_days_en(p.reminders_keep_days)} more; {left['en']}.",
    }


def _conversations_kept(p: Periods) -> dict[str, str]:
    left = p.leaver()
    return {
        "de": f"Die letzten {p.chat_lines} Nachrichten, bis Sie den Verlauf löschen; {left['de']}.",
        "en": f"The latest {p.chat_lines} messages, until you delete the conversation; "
        f"{left['en']}.",
    }


def _settings_kept(p: Periods) -> dict[str, str]:
    left = p.leaver()
    return {
        "de": f"Solange Ihr Konto besteht, {left['de']}. Sie ändern sie unter Assistant.",
        "en": f"As long as your account exists, {left['en']}. You change them under Assistant.",
    }


def _journal_kept(p: Periods) -> dict[str, str]:
    left = p.leaver()
    return {
        "de": f"Ihr Protokoll bis zum Ende Ihres Kontos, {left['de']}; "
        "Nachweise über Löschungen bleiben ohne Inhalt unveränderlich bestehen.",
        "en": f"Your log until your account ends, {left['en']}; "
        "proof of deletions stays unchangeable, without content.",
    }


@dataclass(frozen=True)
class Category:
    """A data category of the summary: the tables of the export it counts.

    The purpose is fixed; the retention is stated from the retention settings
    of the installation (`Periods`), so the area names what the runs keep.
    """

    tables: tuple[str, ...]
    erasure: str  # self | none
    title: dict[str, str]
    purpose: dict[str, str]
    retention: Callable[[Periods], dict[str, str]]


CATEGORIES: dict[str, Category] = {
    "memory": Category(
        ("memory_entries",),
        "self",
        {"de": "Gedächtnis", "en": "Memory"},
        {
            "de": "Damit Assistant Ihre Vorlieben kennt.",
            "en": "So the assistant knows your preferences.",
        },
        _memory_kept,
    ),
    "reminders": Category(
        ("reminders",),
        "self",
        {"de": "Erinnerungen", "en": "Reminders"},
        {"de": "Damit Assistant Sie erinnert.", "en": "So the assistant reminds you."},
        _reminders_kept,
    ),
    "conversations": Category(
        ("web_chat_lines",),
        "self",
        {"de": "Chatverlauf", "en": "Conversation"},
        {
            "de": "Damit Sie Ihr Gespräch mit Assistant nachlesen.",
            "en": "So you can read your conversation with the assistant again.",
        },
        _conversations_kept,
    ),
    "settings": Category(
        ("person_settings",),
        "none",
        {"de": "Einstellungen", "en": "Settings"},
        {"de": "Wie Ihr Assistant arbeitet.", "en": "How your assistant works."},
        _settings_kept,
    ),
    "journal": Category(
        ("governance", "memory_deletions", "memory_log"),
        "none",
        {"de": "Protokoll der Vorgänge", "en": "Log of operations"},
        {
            "de": "Nachweis, was Assistant getan und gelöscht hat, ohne Inhalt.",
            "en": "Proof of what the assistant did and deleted, without content.",
        },
        _journal_kept,
    ),
}


class ProblemError(Exception):
    """An answer of the contract's error format."""

    def __init__(self, status: int, code: str, module_code: str = "", **extra: Any) -> None:
        super().__init__(code)
        self.status, self.code, self.module_code, self.extra = status, code, module_code, extra


def problem(status: int, code: str, module_code: str = "", **extra: Any) -> JSONResponse:
    body: dict[str, Any] = {"status": status, "code": code, **extra}
    if module_code:
        body["module_code"] = module_code
    headers = dict(NO_STORE)
    if "etag" in extra:
        headers["ETag"] = extra["etag"]
    return JSONResponse(body, status, headers=headers, media_type=PROBLEM)


def route_error(path: str, status: int, module_code: str) -> JSONResponse | None:
    """The middleware's refusal on a route of the area, in the contract's format."""
    if path != BASE and not path.startswith(f"{BASE}/"):
        return None
    code = CONTRACT_CODES.get(module_code, "forbidden" if status == 403 else "unauthorized")  # noqa: PLR2004
    return problem(status, code, module_code)


def _quoted(digest_of: object) -> str:
    raw = json.dumps(digest_of, sort_keys=True, ensure_ascii=False, default=str)
    return '"' + hashlib.sha256(raw.encode()).hexdigest()[:40] + '"'


def _stamp(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(8)}"


def item_of(eid: int, e: MemoryEntry) -> dict[str, Any]:
    """One entry in the shape of the collection: content, origin, label and expiry."""
    fields: dict[str, Any] = {
        "text": e.content,
        "origin": {
            # The room id of the conversation is not shown; it names no title either.
            "source": {"kind": "conversation"},
            "created_at": _stamp(e.created_at or e.origin_at),
            "created_by": "assistant" if e.derived else "person",
        },
        "label": e.label,
        # In use, or blocked because the person may no longer see the source (ASS-07).
        "status": e.state,
    }
    if e.expires_at is not None:
        fields["expires"] = datetime.fromtimestamp(e.expires_at, UTC).date().isoformat()
    # A locked entry is only deleted, never changed (ASS-06-A5).
    operations = ["update", "delete"] if e.state == ACTIVE else ["delete"]
    state = "active" if e.state == ACTIVE else "ended"
    item = {"id": str(eid), "state": state, "fields": fields, "operations": operations}
    return {**item, "etag": _quoted(["item", item])}


def collection_etag(items: list[dict[str, Any]]) -> str:
    return _quoted(["collection", [(i["id"], i["etag"]) for i in items]])


def _page_token(offset: int) -> str:
    return base64.urlsafe_b64encode(f"o{offset}".encode()).decode().rstrip("=")


def _offset(token: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
    except ValueError:
        raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID") from None
    if not re.fullmatch(r"o\d{1,6}", raw):
        raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
    return int(raw[1:])


def _query(request: Request, allowed: tuple[str, ...]) -> dict[str, str]:
    """The query parameters of the route, each once; any other is refused (ASS-09-A3)."""
    items = list(request.query_params.multi_items())
    names = [k for k, _ in items]
    if any(k not in allowed for k in names) or len(names) != len(set(names)):
        raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
    return dict(items)


def text_problems(body: dict[str, Any]) -> list[dict[str, str]]:
    """Field errors of a corrected entry: the same rules as a new one (FA-51, FA-53)."""
    errors = [
        {"pointer": f"/{k}", "code": "read_only" if k in READ_ONLY else "unknown_key"}
        for k in body
        if k not in EDITABLE
    ]
    text = body.get("text")
    if "text" not in body:
        errors.append({"pointer": "/text", "code": "required"})
    elif not isinstance(text, str):
        errors.append({"pointer": "/text", "code": "wrong_type"})
    elif not text.strip():
        errors.append({"pointer": "/text", "code": "required"})
    elif len(text) > TEXT_MAX:
        errors.append({"pointer": "/text", "code": "too_long"})
    elif any(not (c.isprintable() or c in "\n\t") for c in text):
        errors.append(
            {"pointer": "/text", "code": "not_allowed", "module_code": "ASSIST-API-INVALID"}
        )
    elif blocked_topic(text) is not None:
        errors.append(
            {
                "pointer": "/text",
                "code": "not_allowed",
                "module_code": "ASSIST-MEMORY-BLOCKED-TOPIC",
            }
        )
    return errors


@dataclass
class Kept:
    """The first answer to an idempotency key; `status` 0 while the request runs."""

    fingerprint: str
    at: float
    status: int = 0
    body: bytes = b""
    headers: tuple[tuple[str, str], ...] = ()


Handler = Callable[[Request, Caller], Awaitable[Response]]
Route = Callable[[Request], Awaitable[Response]]


def register(app: FastAPI, state: Installation) -> None:  # noqa: C901, PLR0915
    keys: dict[tuple[str, str, str, str], Kept] = {}

    def caller_of(request: Request) -> Caller:
        caller: Caller = request.state.caller
        # The area is the person's own; the administration has no view here (DS-06).
        if MEMBER not in caller.roles:
            raise ProblemError(403, "forbidden", "ASSIST-API-FORBIDDEN")
        return caller

    def cid(request: Request) -> str:
        sent = request.headers.get("X-Papaia-Correlation-Id", "")
        return sent if CORRELATION.fullmatch(sent) else str(request.state.correlation_id)

    async def refuse_stranger(request: Request) -> None:
        """The administration has no route to entries: its attempt is logged (ASS-10-A2)."""
        caller: Caller = request.state.caller
        if MEMBER not in caller.roles and request.path_params["group"] == COLLECTION:
            await log_refusal(request, caller, request.path_params["item"])

    async def log_refusal(request: Request, caller: Caller, raw: str) -> None:
        if state.shared is None or not ml.ENTRY.fullmatch(raw):
            return
        note = ml.refused(
            sub=caller.subject,
            roles=caller.roles,
            azp=caller.azp,
            correlation_id=cid(request),
            at=time.time(),
            entry=raw,
        )
        await state.shared.memory_refused(caller.subject, note)

    def note(
        request: Request, caller: Caller, operation: str, *, entry: str = ml.ALL, **kw: Any
    ) -> ml.Note:
        return ml.by_person(
            operation,
            sub=caller.subject,
            azp=caller.azp,
            correlation_id=cid(request),
            at=time.time(),
            entry=entry,
            **kw,
        )

    def without_store(written: ml.Note) -> None:
        """Without assist-db the row goes to the service's audit log (stand-in)."""
        if state.shared is None:
            state.audit(written.event)

    def audit(request: Request, caller: Caller, operation: str, effect: str, **kw: Any) -> None:
        state.audit.person_operation(
            sub=caller.subject,
            correlation_id=cid(request),
            client=caller.azp,
            operation=operation,
            effect=effect,
            **kw,
        )

    def fresh(caller: Caller) -> None:
        if not ps.fresh(caller.auth_time, now=time.time()):
            raise ProblemError(403, "step_up_required", max_age=ps.STEP_UP_MAX_AGE)

    def if_match(request: Request, current: str) -> None:
        sent = request.headers.get("If-Match")
        if not sent:
            raise ProblemError(428, "precondition_required", "ASSIST-SETTINGS-IF-MATCH")
        if sent.strip() != current:
            raise ProblemError(412, "stale", "ASSIST-SETTINGS-STALE", etag=current)

    async def body_of(request: Request, *, empty: object = None) -> Any:
        raw = await request.body()
        if not raw:
            if empty is None:
                raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
            return empty
        try:
            return json.loads(raw)
        except ValueError:
            raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID") from None

    def endpoint(
        name: str, fn: Handler, *, write: bool
    ) -> Callable[[Request], Awaitable[Response]]:
        async def handle(request: Request) -> Response:
            request.scope["route_name"] = name
            try:
                if name == "me_v2_item":
                    await refuse_stranger(request)
                caller = caller_of(request)
                if write:
                    return await idempotent(request, caller, fn)
                return await fn(request, caller)
            except ProblemError as exc:
                return problem(exc.status, exc.code, exc.module_code, **exc.extra)

        return handle

    async def idempotent(request: Request, caller: Caller, fn: Handler) -> Response:
        sent = KEY_FORM.fullmatch(request.headers.get("Idempotency-Key", "").strip())
        if sent is None:
            raise ProblemError(400, "malformed_request", "ASSIST-API-IDEMPOTENCY-MISSING")
        now = time.time()
        for slot in [s for s, k in keys.items() if now - k.at > KEY_TTL_S]:
            del keys[slot]
        raw = await request.body()
        fingerprint = hashlib.sha256(
            request.headers.get("If-Match", "").encode() + b"\0" + raw
        ).hexdigest()
        slot = (caller.subject, request.method, request.url.path, sent.group(1))
        seen = keys.get(slot)
        if seen is not None:
            if seen.fingerprint != fingerprint or not seen.status:
                raise ProblemError(409, "conflict", "ASSIST-API-IDEMPOTENCY")
            return Response(seen.body, seen.status, headers=dict(seen.headers))
        keys[slot] = Kept(fingerprint, now)
        try:
            response = await fn(request, caller)
        except BaseException:
            del keys[slot]
            raise
        if response.status_code >= 400:  # noqa: PLR2004
            # A refused request did nothing; the person may send it again.
            del keys[slot]
            return response
        kept = tuple(
            (k, v)
            for k, v in response.headers.items()
            if k.lower() in ("content-type", "cache-control", "etag", "location")
        )
        keys[slot] = Kept(fingerprint, now, response.status_code, bytes(response.body), kept)
        return response

    def ok(body: dict[str, Any], status: int = 200, **headers: str) -> JSONResponse:
        return JSONResponse(body, status, headers={**NO_STORE, **headers})

    # -- reading ---------------------------------------------------------------

    async def entries(person: str) -> list[tuple[int, MemoryEntry]]:
        if state.shared is not None:
            found = await state.shared.memory(person)
        else:
            found = state.memory.view(person)
        # The read applies the ceiling at once, like the core before a model request.
        now = time.time()
        return sorted(
            ((i, e) for i, e in found if not state.memory.policy.due(e, now=now)),
            key=lambda x: x[0],
        )

    async def items(person: str) -> list[dict[str, Any]]:
        return [item_of(i, e) for i, e in await entries(person)]

    async def read_all(request: Request, caller: Caller) -> Response:
        _query(request, ())
        person = caller.subject
        await state.load_settings(person)
        groups: dict[str, Any] = {}
        for gid in ps.GROUPS:
            view = personal.view(state, person, gid)
            groups[gid] = {k: v for k, v in view.items() if k != "runtime" or v}
        listed = await items(person)
        groups[COLLECTION] = {"etag": collection_etag(listed), "count": len(listed)}
        mine = await reminder_items(person)
        groups[mr.GROUP] = {"etag": mr.collection_etag(mine), "count": len(mine)}
        return ok({"contract": CONTRACT, "module": MODULE, "groups": groups})

    async def reminder_items(person: str) -> list[dict[str, Any]]:
        return [mr.item_of(r) for r in await state.reminders.listing(person)]

    async def list_items(request: Request, caller: Caller) -> Response:
        group = request.path_params["group"]
        if group not in (COLLECTION, mr.GROUP):
            raise ProblemError(404, "unknown_group", "ASSIST-API-NOT-FOUND")
        query = _query(request, ("limit", "page_token", "q"))
        try:
            limit = int(query.get("limit", LIMIT_DEFAULT))
        except ValueError:
            raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID") from None
        q = query.get("q")
        token = query.get("page_token")
        if not 1 <= limit <= LIMIT_MAX or (q is not None and not QUERY_MIN <= len(q) <= QUERY_MAX):
            raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
        if token is not None and not PAGE_TOKEN.fullmatch(token):
            raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
        offset = _offset(token) if token is not None else 0
        if group == mr.GROUP:
            listed = await reminder_items(caller.subject)
            etag = mr.collection_etag(listed)
        else:
            listed = await items(caller.subject)
            etag = collection_etag(listed)
        if q is not None:
            needle = q.casefold()
            listed = [i for i in listed if needle in str(i["fields"]["text"]).casefold()]
        page = listed[offset : offset + limit]
        more = offset + limit < len(listed)
        return ok(
            {
                "etag": etag,
                "items": page,
                "next_page_token": _page_token(offset + limit) if more else None,
            },
            ETag=etag,
        )

    # -- settings --------------------------------------------------------------

    async def replace_group(request: Request, caller: Caller) -> Response:
        group = request.path_params["group"]
        if group in (COLLECTION, mr.GROUP):
            raise ProblemError(405, "not_allowed_now", "ASSIST-API-INVALID")
        if group not in ps.GROUPS:
            raise ProblemError(404, "unknown_group", "ASSIST-API-NOT-FOUND")
        person = caller.subject
        await state.load_settings(person)
        before = personal.view(state, person, group)
        if_match(request, before["etag"])
        body = await body_of(request)
        if not isinstance(body, dict):
            raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
        if ps.GROUPS[group].sensitive:
            # Every write of a sensitive group needs a recent sign-in (contract 2).
            fresh(caller)
        change, problems = personal.check(state, group, body)
        if problems:
            errors = [{"pointer": p, "code": e, "module_code": c} for p, c, e in problems]
            raise ProblemError(422, "invalid", "ASSIST-SETTINGS-INVALID", errors=errors)
        try:
            state.change_settings(person, change)
        except SettingsError as exc:
            raise ProblemError(422, "invalid", exc.code, errors=[]) from exc
        await state.store_settings(person)
        after = personal.view(state, person, group)
        changed = sorted(k for k, v in after["values"].items() if before["values"].get(k) != v)
        operation_id = _new_id("op")
        audit(
            request,
            caller,
            "me_settings_replace",
            "write",
            objects=[group, *changed],
            count=len(changed),
        )
        result: dict[str, Any] = {
            "etag": after["etag"],
            "values": after["values"],
            "operation_id": operation_id,
        }
        if after["runtime"]:
            result["runtime"] = after["runtime"]
        return ok(result, ETag=after["etag"])

    # -- the memory ------------------------------------------------------------

    async def own(person: str, raw: str) -> tuple[int, MemoryEntry]:
        """The person's entry, or 404 as for one that does not exist (ASS-02-A1)."""
        for eid, e in await entries(person):
            if str(eid) == raw:
                return eid, e
        raise ProblemError(404, "unknown_item", "ASSIST-API-NOT-FOUND")

    async def item_operation(request: Request, caller: Caller) -> Response:
        if request.path_params["group"] == mr.GROUP:
            return await reminder_operation(request, caller)
        if request.path_params["group"] != COLLECTION:
            raise ProblemError(404, "unknown_group", "ASSIST-API-NOT-FOUND")
        operation = request.path_params["operation"]
        if operation not in ("update", "delete"):
            raise ProblemError(404, "unknown_operation", "ASSIST-API-NOT-FOUND")
        person = caller.subject
        raw = request.path_params["item"]
        try:
            eid, e = await own(person, raw)
        except ProblemError:
            await log_refusal(request, caller, raw)
            raise
        current = item_of(eid, e)
        if_match(request, current["etag"])
        if operation not in current["operations"]:
            raise ProblemError(409, "not_allowed_now", "ASSIST-API-INVALID")
        if operation == "delete":
            return await delete_one(request, caller, eid)
        body = await body_of(request)
        if not isinstance(body, dict):
            raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
        if errors := text_problems(body):
            raise ProblemError(422, "invalid", "ASSIST-SETTINGS-INVALID", errors=errors)
        text = str(body["text"]).strip()
        changed_note = note(request, caller, ml.CHANGED, entry=str(eid))
        if not await correct(person, eid, e.content, text, changed_note):
            # Changed by another route since the read: the current version.
            _, now_e = await own(person, str(eid))
            raise ProblemError(
                412, "stale", "ASSIST-SETTINGS-STALE", etag=item_of(eid, now_e)["etag"]
            )
        _, changed = await own(person, str(eid))
        operation_id = _new_id("op")
        await journal(person, "memory.changed", {"entry": str(eid), "operation": operation_id})
        without_store(changed_note)
        item = item_of(eid, changed)
        return ok({"operation_id": operation_id, "item": item}, ETag=item["etag"])

    async def correct(person: str, eid: int, expected: str, text: str, n: ml.Note) -> bool:
        if state.shared is not None:
            return await state.shared.correct(person, eid, expected, text, n)
        return state.memory.correct(person, eid, expected, text)

    async def journal(person: str, action: str, facts: dict[str, str]) -> None:
        if state.shared is not None:
            await state.shared.journal(person, action, facts)

    def erasure(write: Callable[[Any], object]) -> None:
        """One line of the erasure journal before a deletion commits (ASS-19-A2, ADR 0048).

        Without its line a deletion would come back with a restored backup, so
        a journal that cannot be written refuses the deletion.
        """
        if state.erasure is None:
            return
        try:
            write(state.erasure)
        except JournalError:
            raise ProblemError(503, "maintenance", "ASSIST-ERASURE-JOURNAL") from None

    async def delete_one(request: Request, caller: Caller, eid: int) -> Response:
        person = caller.subject
        deleted = note(request, caller, ml.DELETED, entry=str(eid))
        erasure(lambda e: e.memory(person, eid, reason=PERSON_REQUEST, correlation_id=cid(request)))
        try:
            if state.shared is not None:
                await state.shared.forget(person, eid, deleted)
            else:
                state.memory.delete(person, eid)
        except KeyError:
            raise ProblemError(404, "unknown_item", "ASSIST-API-NOT-FOUND") from None
        receipt, operation_id = _new_id("rcpt"), _new_id("op")
        await journal(
            person,
            "memory.deleted",
            {"entry": str(eid), "receipt": receipt, "operation": operation_id, "count": "1"},
        )
        without_store(deleted)
        return ok({"operation_id": operation_id, "receipt_id": receipt, "deleted": 1})

    async def forget_all(request: Request, person: str, deleted: ml.Note) -> int:
        erasure(lambda e: e.memory_all(person, reason=PERSON_REQUEST, correlation_id=cid(request)))
        if state.shared is not None:
            return await state.shared.forget_all(person, deleted)
        mine = [i for i, _ in state.memory.view(person)]
        for i in mine:
            state.memory.delete(person, i)
        without_store(deleted.completed(count=len(mine)))
        return len(mine)

    async def delete_all(request: Request, caller: Caller) -> Response:
        if request.path_params["group"] != COLLECTION:
            raise ProblemError(404, "unknown_group", "ASSIST-API-NOT-FOUND")
        person = caller.subject
        if_match(request, collection_etag(await items(person)))
        fresh(caller)
        n = await forget_all(
            request, person, note(request, caller, ml.DELETED, name="me_memory_delete_all")
        )
        receipt, operation_id = _new_id("rcpt"), _new_id("op")
        await journal(
            person,
            "memory.deleted",
            {"entry": "*", "receipt": receipt, "operation": operation_id, "count": str(n)},
        )
        return ok({"operation_id": operation_id, "receipt_id": receipt, "deleted": n})

    async def create_entry(request: Request, caller: Caller) -> Response:
        """The action "Eintrag anlegen" (ME-48, ASS-47-A3): the person writes it, no model."""
        body = await body_of(request)
        if not isinstance(body, dict):
            raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
        if errors := text_problems(body):
            raise ProblemError(422, "invalid", "ASSIST-SETTINGS-INVALID", errors=errors)
        person = caller.subject
        created = note(request, caller, ml.CREATED)
        code, eid = await state.write_memory(
            person, str(body["text"]).strip(), origin_room="me", written=created
        )
        if eid is None:
            if code == "ASSIST-MEMORY-OFF":
                raise ProblemError(409, "not_allowed_now", code)
            errors = [{"pointer": "/text", "code": "not_allowed", "module_code": code}]
            raise ProblemError(422, "invalid", "ASSIST-SETTINGS-INVALID", errors=errors)
        _, stored = await own(person, str(eid))
        operation_id = _new_id("op")
        await journal(person, "memory.created", {"entry": str(eid), "operation": operation_id})
        without_store(created.completed(entry=str(eid)))
        item = item_of(eid, stored)
        return ok(
            {"operation_id": operation_id, "item": item},
            201,
            ETag=item["etag"],
            Location=f"{BASE}/{COLLECTION}/items/{eid}",
        )

    # -- reminders (ASS-18, ASS-20, ME-06, ME-48) ------------------------------

    def refused(exc: rem.ReminderError) -> ProblemError:
        if exc.code == "ASSIST-REMINDER-UNKNOWN":
            return ProblemError(404, "unknown_item", exc.code)
        if exc.code == "ASSIST-REMINDER-NOT-NOW":
            return ProblemError(409, "not_allowed_now", exc.code)
        if exc.code == "ASSIST-REMINDER-STALE":
            return ProblemError(412, "stale", exc.code)
        pointer = {"ASSIST-REMINDER-TEXT": "/text", "ASSIST-REMINDER-REPEAT": "/repeat"}
        errors = [
            {
                "pointer": pointer.get(exc.code, "/due"),
                "code": "not_allowed" if exc.code != "ASSIST-REMINDER-PAST" else "invalid_datetime",
                "module_code": exc.code,
            }
        ]
        return ProblemError(422, "invalid", exc.code, errors=errors)

    async def create_item(request: Request, caller: Caller) -> Response:
        if request.path_params["group"] == COLLECTION:
            return await create_entry(request, caller)
        if request.path_params["group"] != mr.GROUP:
            raise ProblemError(404, "unknown_group", "ASSIST-API-NOT-FOUND")
        body = await body_of(request)
        values, errors = mr.check(
            body, now=state.clock(), create=True, recurring=state.reminders_recurring
        )
        if errors:
            raise ProblemError(422, "invalid", "ASSIST-SETTINGS-INVALID", errors=errors)
        moment, tz = values["due"]
        try:
            r = await state.reminders.create(
                caller.subject,
                values["text"],
                moment,
                tz,
                max_active=state.reminders_max_active,
                recurrence=values.get("repeat", "none"),
            )
        except rem.ReminderError as exc:
            # ASS-13-A5: the limit of open reminders; nothing was saved.
            raise ProblemError(409, "not_allowed_now", exc.code) from None
        audit(
            request,
            caller,
            "me_reminders_create",
            "write",
            objects=[mr.GROUP, *sorted(values)],
            count=len(values),
            object_ref={"type": "reminder", "id": r.id},
        )
        await usage.count(state.usage, state.clock(), usage.REMINDERS, "", caller.subject)
        item = mr.item_of(r)
        return ok(
            {"operation_id": _new_id("op"), "item": item},
            201,
            ETag=item["etag"],
            Location=f"{BASE}/{mr.GROUP}/items/{r.id}",
        )

    async def reminder_operation(request: Request, caller: Caller) -> Response:
        operation = request.path_params["operation"]
        if operation not in ("update", "delete", "end", "renew"):
            raise ProblemError(404, "unknown_operation", "ASSIST-API-NOT-FOUND")
        person, rid = caller.subject, request.path_params["item"]
        r = await state.reminders.get(person, rid) if len(rid) <= 64 else None  # noqa: PLR2004
        if r is None:
            raise ProblemError(404, "unknown_item", "ASSIST-API-NOT-FOUND")
        current = mr.item_of(r)
        if_match(request, current["etag"])
        if operation not in current["operations"]:
            raise ProblemError(409, "not_allowed_now", "ASSIST-API-INVALID")
        ref = {"type": "reminder", "id": rid}
        if operation == "delete":
            erasure(lambda e: e.reminder(person, rid, correlation_id=cid(request)))
            if not await state.reminders.delete(person, rid):
                raise ProblemError(404, "unknown_item", "ASSIST-API-NOT-FOUND")
            receipt, operation_id = _new_id("rcpt"), _new_id("op")
            audit(
                request,
                caller,
                "me_reminders_delete",
                "delete",
                objects=[mr.GROUP],
                count=1,
                object_ref=ref,
            )
            return ok({"operation_id": operation_id, "receipt_id": receipt, "deleted": 1})
        body = await body_of(request, empty={})
        now = state.clock()
        if operation == "update":
            values, errors = mr.check(
                body, now=now, create=False, recurring=state.reminders_recurring
            )
        else:
            values, errors = {}, mr.check(body, now=now, create=False, recurring=True)[1]
            errors += [
                {"pointer": f"/{k}", "code": "not_allowed"} for k in body if k in mr.EDITABLE
            ]
        if errors:
            raise ProblemError(422, "invalid", "ASSIST-SETTINGS-INVALID", errors=errors)
        moment, tz = values.get("due", (None, ""))
        try:
            changed = await rem.act(
                state.reminders,
                person,
                rid,
                mr.action_of(r, operation),
                version=r.version,
                now=now,
                due_at=moment,
                text=values.get("text"),
                recurrence=values.get("repeat"),
                recurring=state.reminders_recurring,
                keep_days=state.reminders_keep_days,
                tz=tz,
            )
        except rem.ReminderError as exc:
            raise refused(exc) from None
        audit(
            request,
            caller,
            f"me_reminders_{operation}",
            "write",
            objects=[mr.GROUP, *sorted(values)],
            count=max(len(values), 1),
            object_ref=ref,
        )
        item = mr.item_of(changed)
        return ok({"operation_id": _new_id("op"), "item": item}, ETag=item["etag"])

    # -- data ------------------------------------------------------------------

    async def export_of(caller: Caller) -> dict[str, Any]:
        if state.exporter is None:
            raise ProblemError(503, "maintenance", "ASSIST-DATA-UNAVAILABLE")
        # Always the person of the token: nobody exports for someone else (DS-06).
        exported: dict[str, Any] = await state.exporter(caller.subject)
        return exported

    async def summary(request: Request, caller: Caller) -> Response:
        _query(request, ())
        tables = (await export_of(caller)).get("tables", {})
        periods = Periods.of(state)
        categories = [
            {
                "id": cid_,
                "title": c.title,
                "count": sum(len(tables.get(t) or []) for t in c.tables),
                "data_class": "personal",
                "purpose": c.purpose,
                "retention": c.retention(periods),
            }
            for cid_, c in CATEGORIES.items()
        ]
        return ok({"contract": CONTRACT, "categories": categories})

    async def export(request: Request, caller: Caller) -> Response:
        _query(request, ())
        # The export holds the content: a recent sign-in (contract 2, class personal).
        fresh(caller)
        exported = await export_of(caller)
        await exported_note(request, caller, exported)
        return ok({"contract": CONTRACT, "module": MODULE, **exported})

    async def exported_note(request: Request, caller: Caller, exported: dict[str, Any]) -> None:
        """The export is the person's own; her log names it with the count of entries."""
        entries = (exported.get("tables") or {}).get(COLLECTION) or []
        written = note(request, caller, ml.EXPORTED, count=len(entries))
        if state.shared is not None:
            await state.shared.log_memory(caller.subject, [written])
        without_store(written)

    async def activity(request: Request, caller: Caller) -> Response:
        """Contract 2 "Activity": the person's latest writes on the memory, without values."""
        _query(request, ())
        lines = await state.shared.memory_log(caller.subject) if state.shared else []
        entries = [a for a in (line.activity() for line in lines) if a is not None]
        return ok({"entries": entries[: ml.LOG_MAX]})

    async def erase(request: Request, caller: Caller) -> Response:
        category = request.path_params["category"]
        spec = CATEGORIES.get(category)
        if spec is None or spec.erasure != "self":
            raise ProblemError(404, "unknown_group", "ASSIST-API-NOT-FOUND")
        body = await body_of(request, empty={})
        if body != {}:
            raise ProblemError(400, "malformed_request", "ASSIST-API-INVALID")
        fresh(caller)
        person = caller.subject
        if category == "memory":
            n = await forget_all(
                request, person, note(request, caller, ml.DELETED, name=f"me_erase_{category}")
            )
        elif category == "reminders":
            erasure(
                lambda e: e.reminders_all(
                    person, reason=PERSON_REQUEST, correlation_id=cid(request)
                )
            )
            n = await state.reminders.erase(person)
        else:
            n = len(await state.chat.lines(person))
            await state.chat.clear(person)
        receipt, operation_id = _new_id("rcpt"), _new_id("op")
        await journal(
            person,
            "data.erased",
            {"category": category, "receipt": receipt, "operation": operation_id, "count": str(n)},
        )
        if category != "memory":
            audit(
                request,
                caller,
                f"me_erase_{category}",
                "delete",
                objects=list(spec.tables),
                count=n,
            )
        return ok(
            {
                "receipt_id": receipt,
                "operation_id": operation_id,
                "mode": "self",
                "state": "done",
                "deleted": n,
            }
        )

    routes: tuple[tuple[str, str, str, Handler, bool], ...] = (
        ("me_v2_read", "GET", BASE, read_all, False),
        ("me_v2_summary", "GET", f"{BASE}/data/summary", summary, False),
        ("me_v2_export", "GET", f"{BASE}/data/export", export, False),
        ("me_v2_activity", "GET", f"{BASE}/data/activity", activity, False),
        ("me_v2_erase", "POST", f"{BASE}/data/{{category}}/erase", erase, True),
        ("me_v2_replace", "PUT", f"{BASE}/{{group}}", replace_group, True),
        ("me_v2_items", "GET", f"{BASE}/{{group}}/items", list_items, False),
        ("me_v2_create", "POST", f"{BASE}/{{group}}/items", create_item, True),
        ("me_v2_delete_all", "POST", f"{BASE}/{{group}}/delete_all", delete_all, True),
        (
            "me_v2_item",
            "POST",
            f"{BASE}/{{group}}/items/{{item}}/{{operation}}",
            item_operation,
            True,
        ),
    )
    for name, method, path, fn, write in routes:
        app.add_api_route(
            path,
            endpoint(name, fn, write=write),
            methods=[method],
            name=name,
            include_in_schema=False,
        )
