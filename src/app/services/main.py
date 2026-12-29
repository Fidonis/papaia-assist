"""Entry point of the services: `python -m app.services.main <service>`.

One image, one process per service (assist-api, assist-reader, assist-core,
assist-gate, assist-timer). Settings come from the environment only; there is
no `.env` file in the image. Each process but the due service listens on port
8080; assist-api also listens on 8081 for the Assistant's own services.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import signal
import ssl
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from papaia_kit.authz import JwksCache, KeyProvider

from app import logs
from app.api.app import create_app
from app.api.signin import WebSignIn
from app.api.state import Installation
from app.auth.assist_context import ContextError, ContextSigner
from app.auth.audit import AuditLog
from app.auth.client_key import client_auth_from_env, refuse_client_secret
from app.auth.realm import (
    AUDIENCE,
    AllowListFile,
    BackChannelLogout,
    EndedSessions,
    LogoutTokens,
    RealmVerifier,
    ReloadingChain,
    realm_chain,
)
from app.auth.revocations import loader_from_env
from app.core.catch_up import EVENT_TYPE as CATCH_UP_TYPE
from app.core.catch_up import CatchUpModel, CatchUpRequestError, request_of
from app.core.gate import APPROVAL_LEVEL
from app.core.halt import watch_from_env
from app.core.levels import ACTION_TYPES, Ceilings, Limits, default_ceilings
from app.core.names import DEFAULT_NAME
from app.core.platform_tools import PERSON_ID, Server
from app.core.retention import LeaverPolicy, MemoryPolicy, RetentionError
from app.db.inbox import DbInbox
from app.models.capability import CapabilityCheck
from app.models.client import ModelClient
from app.models.fitness import evaluate
from app.models.gateway import (
    CHAT,
    STRUCTURED,
    ModelError,
    alias_from_env,
    ceiling_from_env,
    env_class,
    timeout_from_env,
)
from app.models.routes import CatalogRoutes
from app.ops.erasure import eraser_from_env
from app.ops.erasure_link import ApiErasure
from app.ops.metrics import Metrics
from app.pki import PkiError, ServicePki, service_pki, with_database_tls
from app.services.core_worker import AssistantConfig, Worker
from app.services.flow_address import flow_url_from_env
from app.services.inlet import Inlet, InletError
from app.services.reader_service import create_reader_app

if TYPE_CHECKING:
    from app.core.turn import ReaderPort
    from app.services.gate_flow import Drafts, GateWorkflows
    from app.services.gate_link import GateClient
    from app.services.gate_tools import GateTools

ROOT = Path(__file__).resolve().parents[3]
SERVICES = ("assist-api", "assist-reader", "assist-core", "assist-gate")
# The client context from the platform's PKI for links between the services of
# Assist (ADR 0037); None without PAPAIA_PKI_DIR.
_INTERNAL_TLS: list[ssl.SSLContext] = []


def internal(url: str, timeout: float) -> httpx.AsyncClient:
    """A client for another service of Assist: with the PKI over its CA and client certificate."""
    verify: ssl.SSLContext | bool = True
    if _INTERNAL_TLS and url.startswith("https://"):
        verify = _INTERNAL_TLS[0]
    return httpx.AsyncClient(base_url=url, timeout=timeout, verify=verify)


def erasure_lines_from_env(env: Mapping[str, str]) -> ApiErasure | None:
    """assist-core's way to the journal: assist-api at `ASSIST_ERASURE_WRITER_URL`.

    The core binds the module's journal into assist-api and assist-migrate only; the
    core of Assist asks assist-api for each line, signed with `ASSIST_INLET_SECRET`.
    Unset, the core deletes without a line, as an installation without a journal does.
    """
    url = env.get("ASSIST_ERASURE_WRITER_URL", "")
    if not url:
        return None
    secret = env.get("ASSIST_INLET_SECRET", "")
    if not secret:
        raise SystemExit("ASSIST_ERASURE_WRITER_URL needs ASSIST_INLET_SECRET")
    return ApiErasure(internal(url, 10), secret=secret)


def _env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise SystemExit(f"{name} must be set")
    return value


class Inbox(Protocol):
    async def put(self, event: dict[str, Any]) -> bool: ...

    async def backlog(self) -> int: ...


def core_app(
    inbox: Inbox,
    *,
    secrets: dict[str, str],
    metrics: Metrics | None = None,
    metrics_token: str | None = None,
    worker: Worker | None = None,
    capability: CapabilityCheck | None = None,
    catch_up: CatchUpModel | None = None,
) -> FastAPI:
    """assist-core: takes conversation events through the inlet (AR-02).

    A taken event is stored before the 202 goes out, so a restart loses none
    (NF-09); a repeat after a restart is dropped by the inbox key. With the
    model, `/room/catch-up` answers assist-api's "What did I miss?" at once,
    signed the same way and stored nowhere (ADR 0057).
    """

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(worker.serve()) if worker is not None else None
        # The capability check at the start (ASS-36-A3); turns ask it again later.
        probe = asyncio.create_task(capability.current()) if capability is not None else None
        yield
        for running in (task, probe):
            if running is not None:
                running.cancel()

    app = FastAPI(
        title="assist-core", openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan
    )
    # The worker of the conversations, None when the core only stores events.
    app.state.worker = worker
    inlet = Inlet(secrets=secrets)

    async def receive(request: Request) -> Response:
        try:
            event = inlet.receive(await request.body(), dict(request.headers))
        except InletError as exc:
            return JSONResponse({"code": exc.code}, 401)
        if event is not None and await inbox.put(event) and worker is not None:
            worker.submit(event)
        return Response(status_code=202)

    app.add_api_route("/inlet", receive, methods=["POST"])
    if catch_up is not None:
        summary = catch_up

        async def caught_up(request: Request) -> Response:
            try:
                ce = inlet.receive(await request.body(), dict(request.headers))
            except InletError as exc:
                return JSONResponse({"code": exc.code}, 401)
            if ce is None or ce.get("type") != CATCH_UP_TYPE:
                return JSONResponse({"code": "ASSIST-INLET-ENVELOPE"}, 422)
            try:
                lines, lang = request_of(ce.get("data"))
            except CatchUpRequestError:
                return JSONResponse({"code": "ASSIST-INLET-ENVELOPE"}, 422)
            try:
                said = await summary.summarize(lines, lang)
            except ModelError as exc:
                return JSONResponse({"code": exc.code}, 503)
            return JSONResponse(said, headers={"Cache-Control": "no-store"})

        app.add_api_route("/room/catch-up", caught_up, methods=["POST"])
    if metrics is not None and metrics_token:
        expected = f"Bearer {metrics_token}".encode()

        async def scrape(request: Request) -> Response:
            given = request.headers.get("authorization", "").encode()
            if not hmac.compare_digest(given, expected):
                return JSONResponse({"code": "ASSIST-METRICS-AUTH"}, 401)
            return PlainTextResponse(metrics.render(backlog=await inbox.backlog()))

        app.add_api_route("/metrics", scrape, methods=["GET"])
        if capability is not None:

            async def model_status(request: Request) -> Response:
                # The operator's view of the aliases: state and missing features, no content.
                given = request.headers.get("authorization", "").encode()
                if not hmac.compare_digest(given, expected):
                    return JSONResponse({"code": "ASSIST-METRICS-AUTH"}, 401)
                return JSONResponse(capability.known.status())

            app.add_api_route("/status/model", model_status, methods=["GET"])
    return app


class NoWorkspace:
    """The workspace of a person without a connection registry: nothing connected.

    The planner is offered no mail or calendar tool then (`AssistantConfig.tools`),
    so it answers "not connected" instead of "nothing there".
    """

    async def mail_unread(self) -> list[Any]:
        return []

    async def calendar_today(self) -> list[Any]:
        return []

    async def mark_done(self, message_id: str) -> None:
        raise PermissionError("no connection registry")

    async def draft_reply(self, message_id: str, text: str) -> None:
        raise PermissionError("no connection registry")


def _workspace(person: str, tls: ssl.SSLContext | bool | None) -> Any:
    """The person's mail and calendar from the connection registry (ADR 0020, ADR 0021).

    `ASSIST_CONNECT_URL` names the registry of the core profile `connect`
    (papaia ADR 0021); `tls` is how it is reached, checked against the security
    profile at the start. One core serves every person, so the accounts are
    always the event's person's (ASS-01); without the registry (`tls` None)
    nothing is connected.
    """
    from app.security_profile import allow_plaintext  # noqa: PLC0415

    if tls is None:
        return NoWorkspace()
    from app.connectors.connect import ConnectClient, ServiceToken  # noqa: PLC0415
    from app.connectors.registry_workspace import (  # noqa: PLC0415
        CalDavReader,
        RegistryWorkspace,
    )
    from app.security_profile import service_token_allowed  # noqa: PLC0415

    token: Any = ServiceToken(
        httpx.AsyncClient(timeout=10),
        _env("ASSIST_OIDC_ISSUER"),
        client_id=os.environ.get("ASSIST_CORE_CLIENT_ID", "assist-core"),
        client_secret=_env("ASSIST_CORE_CLIENT_SECRET"),
        token_url=os.environ.get("ASSIST_OIDC_TOKEN_URL", ""),
    )
    fallback_ok = service_token_allowed(os.environ)
    if os.environ.get("ASSIST_GATE_URL"):
        from app.services.gate_link import GateClient, PersonFirstToken  # noqa: PLC0415

        # The person's own token through the gate first (ADR 0027); without a
        # grant under kritis the person is asked for a tap.
        gate = GateClient(
            internal(_env("ASSIST_GATE_URL"), 10),
            caller="assist-core",
            secret=_env("ASSIST_GATE_CORE_SECRET"),
        )
        token = PersonFirstToken(gate, person, token if fallback_ok else None)
    registry = ConnectClient(
        httpx.AsyncClient(base_url=_env("ASSIST_CONNECT_URL"), timeout=10, verify=tls),
        token,
        service="assist",
        allow_plaintext=allow_plaintext(os.environ),
    )
    calendar = CalDavReader(
        httpx.AsyncClient(timeout=10),
        zone=os.environ.get("ASSIST_TIMEZONE", "Europe/Berlin"),
    )
    return RegistryWorkspace(registry, person=person, calendar=calendar)


def former_owners(spec: str) -> dict[str, str]:
    """`ASSIST_MIGRATE_OWNERS`: channel id=person id, comma separated (ASS-06-A3).

    Read by the one-shot schema step only, to rekey memory of an older
    installation that kept channel ids as owners. The running services never
    take a person from a setting (ASS-01).
    """
    out: dict[str, str] = {}
    for part in filter(None, (p.strip() for p in spec.split(","))):
        member, _, person = part.partition("=")
        if not member.strip() or not PERSON_ID.fullmatch(person.strip()):
            raise SystemExit("ASSIST_MIGRATE_OWNERS: channel id=person id, comma separated")
        out[member.strip()] = person.strip()
    return out


def context_signer(env: Mapping[str, str], servers: tuple[Server, ...]) -> ContextSigner | None:
    """The gate's key for the signed context; required as soon as a server takes it."""
    path = env.get("ASSIST_CONTEXT_KEY_FILE", "")
    if not path:
        if any(s.context for s in servers):
            raise SystemExit("ASSIST_CONTEXT_KEY_FILE must be set for servers with context")
        return None
    try:
        return ContextSigner.from_file(path, env.get("ASSIST_CONTEXT_ISSUER", ""))
    except ContextError as exc:
        raise SystemExit(f"ASSIST_CONTEXT_KEY_FILE: {exc}") from None


def tool_catalog(env: Mapping[str, str]) -> str:
    """Where the platform catalog lies, the one source of tool servers (ADR 0032, F-ASS-23).

    Mounted read-only by the core; the kit's reader follows it, so a new or
    removed server needs no restart. Without the gate nothing can be called,
    so nothing is offered either.
    """
    if not env.get("ASSIST_GATE_URL"):
        return ""
    return env.get("ASSIST_PLATFORM_CATALOG", "")


def retention_policies(env: Mapping[str, str]) -> tuple[MemoryPolicy, LeaverPolicy]:
    """Ceiling of memory entries and the period until a leaver is erased (ASS-11, ADR 0042).

    `ASSIST_MEMORY_MAX_DAYS`: 1 to 1095, empty 1095. `ASSIST_LEAVER_DELETE_DAYS`: 0 to 90,
    empty 30. A value outside its range stops the start.
    """

    def days(name: str, raw: str, default: int) -> int:
        raw = raw.strip()
        if raw and not (raw.isascii() and raw.isdigit()):
            raise SystemExit(f"{name}: a whole number of days is required")
        return int(raw) if raw else default

    out = (
        days("ASSIST_MEMORY_MAX_DAYS", env.get("ASSIST_MEMORY_MAX_DAYS", ""), 1095),
        days("ASSIST_LEAVER_DELETE_DAYS", env.get("ASSIST_LEAVER_DELETE_DAYS", ""), 30),
    )
    try:
        return MemoryPolicy(max_days=out[0]), LeaverPolicy(delete_after_days=out[1])
    except RetentionError as exc:
        raise SystemExit(f"ASSIST_MEMORY_MAX_DAYS / ASSIST_LEAVER_DELETE_DAYS: {exc}") from None


def retention_settings(env: Mapping[str, str]) -> dict[str, Any]:
    """The retention settings in assist-api, the same as assist-core's (ME-09, DS-05).

    The summary of the personal area names the periods the deletion runs keep;
    assist-api reads them from the same `ASSIST_MEMORY_MAX_DAYS` and
    `ASSIST_LEAVER_DELETE_DAYS`, checked the same way (`retention_policies`).
    """
    from app.core.memory_store import MemoryStore  # noqa: PLC0415

    memory_policy, leaver_policy = retention_policies(env)
    return {"memory": MemoryStore(policy=memory_policy), "leaver_policy": leaver_policy}


def memory_suggestions(env: Mapping[str, str]) -> bool:
    """Suggestions to remember (ASS-12, `ASSIST_MEMORY_SUGGESTIONS`): `on` or `off`, empty off.

    Any other value stops the start instead of being read as one.
    """
    raw = env.get("ASSIST_MEMORY_SUGGESTIONS", "").strip()
    if raw not in ("", "on", "off"):
        raise SystemExit("ASSIST_MEMORY_SUGGESTIONS: on or off")
    return raw == "on"


def company_memory(env: Mapping[str, str]) -> bool:
    """What the company keeps in the answers (`ASSIST_COMPANY_MEMORY`): `on` or `off`, empty off.

    Any other value stops the start instead of being read as one.
    """
    raw = env.get("ASSIST_COMPANY_MEMORY", "").strip()
    if raw not in ("", "on", "off"):
        raise SystemExit("ASSIST_COMPANY_MEMORY: on or off")
    return raw == "on"


def history_max_lines(env: Mapping[str, str]) -> int:
    """Earlier lines of the conversation at the model call (`ASSIST_HISTORY_MAX_LINES`).

    Empty: 20. A value outside 0 to 50 stops the start instead of being read as one.
    """
    from app.core.history import max_lines_from  # noqa: PLC0415

    try:
        return max_lines_from(env.get("ASSIST_HISTORY_MAX_LINES", ""))
    except ValueError as exc:
        raise SystemExit(f"ASSIST_HISTORY_MAX_LINES: {exc}") from None


def memory_per_step(env: Mapping[str, str]) -> int:
    """Memory entries in one model request at most (`ASSIST_MEMORY_PER_STEP`, ASS-07-A5).

    Empty: 20. A value outside 1 to 100 stops the start instead of being read as one.
    """
    from app.core.memory_select import PER_STEP_DEFAULT, PER_STEP_MAX  # noqa: PLC0415

    raw = env.get("ASSIST_MEMORY_PER_STEP", "").strip()
    if not raw:
        return PER_STEP_DEFAULT
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= PER_STEP_MAX:
        raise SystemExit(f"ASSIST_MEMORY_PER_STEP: 1 to {PER_STEP_MAX}")
    return int(raw)


def flow_start_enabled(env: Mapping[str, str]) -> bool:
    """Workflows of Flow can be started: the gate is configured and Flow installed (ADR 0029).

    Flow is installed when the platform catalog holds its entry `flow.runs`
    (ADR 0065); the development stack names Flow with `ASSIST_FLOW_URL`.
    """
    return bool(env.get("ASSIST_GATE_URL")) and bool(flow_url_from_env(env))


def flow_ceilings(env: Mapping[str, str]) -> tuple[Ceilings, bool]:
    """The organisation's ceilings and whether Flow is installed.

    With Flow, a workflow start may go up to approval; everything else that
    affects others keeps the ceiling of its class (SE-21).
    """
    if not flow_start_enabled(env):
        return default_ceilings(), False
    return default_ceilings().with_action(ACTION_TYPES["workflow.start"], APPROVAL_LEVEL), True


def model_client(env: Mapping[str, str], routes: CatalogRoutes | None = None) -> ModelClient:
    """The gateway with the module key the core made (M-02) and the time limit of a call.

    In assist-core every call first asks the route of its alias in the
    platform catalog (`routes`); assist-reader has no catalog and reads only
    what the core sends it.
    """
    return ModelClient(
        httpx.AsyncClient(base_url=_env("ASSIST_LITELLM_URL"), timeout=timeout_from_env(env)),
        key=_env("ASSIST_LITELLM_KEY"),
        routes=routes.route if routes is not None else None,
    )


def model_routes(env: Mapping[str, str]) -> CatalogRoutes:
    """The class of each model route from the platform catalog (ASS-36-A1, PLT-06).

    The catalog's `models[].max_class` is the upper bound of an alias;
    `ASSIST_MODEL_MAX_CLASS` can only lower it. Without a catalog every route
    is closed: the assistant answers with a fixed notice and calls no model.
    """
    from papaia_kit.catalog import ServicesReader  # noqa: PLC0415

    path = env.get("ASSIST_PLATFORM_CATALOG", "").strip()
    if not path:
        _turn_log.warning("ASSIST_PLATFORM_CATALOG not set: no model route has a class")
    return CatalogRoutes(
        ServicesReader(path) if path else None,
        env=env_class(env),
        planner=alias_from_env(
            env.get("ASSIST_PLANNER_MODEL"), "ASSIST_PLANNER_MODEL", CHAT, "tools"
        ),
        reader_alias=alias_from_env(
            env.get("ASSIST_READER_MODEL"), "ASSIST_READER_MODEL", STRUCTURED, "json_schema"
        ),
    )


def reader_from_env(llm: ModelClient, alias: str) -> ReaderPort:
    """Who reads foreign content for the core (AR-04, ASS-35).

    With `ASSIST_READER_URL` (the package): assist-reader, on a network with
    the model gateway alone; the core's own model key then only plans. Without
    it (development stack, one process): the reader in this process.
    """
    from app.core.planner import ModelReader  # noqa: PLC0415
    from app.services.reader_link import ServiceReader  # noqa: PLC0415

    url = os.environ.get("ASSIST_READER_URL", "").strip()
    if not url:
        return ModelReader(llm, model=alias)
    if not re.fullmatch(r"https?://[a-z0-9.-]+(:[0-9]{1,5})?", url):
        raise SystemExit("ASSIST_READER_URL: http(s)://<host>[:<port>] of assist-reader")
    routes = llm.routes
    if routes is None:
        raise SystemExit("assist-reader needs the model routes of the platform catalog")
    # The reader's own model call and a little more for the way there; the text
    # goes with the class of the reader alias's route, read before each request.
    return ServiceReader(
        internal(url, timeout_from_env(os.environ) + 5), route=lambda: routes(alias)
    )


def _assistant_base(*, connected: bool) -> AssistantConfig:
    """What every person's assistant shares: the assistant, its account, the ceilings.

    The person, her account in the channel and her roles are left empty here;
    they come from each signed event (`PersonRuntimes`, ASS-01).
    """
    assistant = _env("ASSIST_ASSISTANT_ID")
    return AssistantConfig(
        assistant=assistant,
        name=os.environ.get("ASSIST_ASSISTANT_NAME") or DEFAULT_NAME,
        # The person and her roles come from the event (PersonRuntimes).
        principal="",
        # The assistant's account in the channel: in the window its id.
        own_id=os.environ.get("ASSIST_CHANNEL_ACCOUNT") or assistant,
        model_class=ceiling_from_env(os.environ),
        roles={},
        # The web workplace is a signed-in session: trust high (SE-07).
        trust_level=int(
            os.environ.get(
                "ASSIST_CHANNEL_TRUST",
                "3" if os.environ.get("ASSIST_CHANNEL", "web") == "web" else "0",
            )
        ),
        # Mail and calendar come only with the registry; without it nothing is
        # connected and the planner is offered no tool of them.
        tools=frozenset(
            {
                "mail_unread",
                "mail_senders",
                "mail_read",
                "mail_mark_done",
                "mail_draft_reply",
                "calendar_today",
            }
            if connected
            else set()
        ),
        ceilings=flow_ceilings(os.environ)[0],
        limits=Limits(flow=flow_ceilings(os.environ)[1], model_fit=False),
        history_max_lines=history_max_lines(os.environ),
        memory_per_step=memory_per_step(os.environ),
        memory_suggestions=memory_suggestions(os.environ),
    )


class PersonGate:
    """assist-gate for the person of each turn (ADR 0029, ADR 0032, ADR 0060).

    The core holds one signed link to the gate per purpose, shared by every
    person. The ports a turn gets name the event's person; the gate checks the
    core's signature and decides for that person on every call, so one
    person's tools or workflows never reach another's turn.
    """

    def __init__(self, tools: GateClient, flow: GateClient | None, drafts: Drafts | None) -> None:
        self.tools, self.flow, self.drafts = tools, flow, drafts

    def for_person(self, person: str, assistant: str) -> tuple[GateWorkflows | None, GateTools]:
        """The released tools and, with Flow, the workflows of this person only."""
        from app.services.gate_flow import GateWorkflows  # noqa: PLC0415
        from app.services.gate_tools import GateTools  # noqa: PLC0415

        if not PERSON_ID.fullmatch(person):
            raise ValueError("a person id is needed for the gate")
        workflows = None
        if self.flow is not None and self.drafts is not None:
            workflows = GateWorkflows(self.flow, person, self.drafts, assistant=assistant)
        return workflows, GateTools(self.tools, person, assistant=assistant)


def person_gate(env: Mapping[str, str]) -> PersonGate | None:
    """The core's links to assist-gate; None without the gate (nothing offered then).

    The core needs only the gate's address and its own caller secret; the gate
    keeps the platform catalog and the releases. Workflows also need Flow.
    """
    if not env.get("ASSIST_GATE_URL"):
        return None
    from app.services.gate_link import GateClient  # noqa: PLC0415

    url, secret = env["ASSIST_GATE_URL"], env.get("ASSIST_GATE_CORE_SECRET", "")
    if not secret:
        raise SystemExit("ASSIST_GATE_CORE_SECRET is not set")
    tools = GateClient(internal(url, 60), caller="assist-core", secret=secret)
    flow = drafts = None
    if flow_start_enabled(env):
        from app.db.workflows import DbDrafts  # noqa: PLC0415

        flow = GateClient(internal(url, 30), caller="assist-core", secret=secret)
        drafts = DbDrafts(_env("ASSIST_DB_DSN"))
    return PersonGate(tools, flow, drafts)


_turn_log = logging.getLogger("assist.turn")


def journal(kind: str, facts: dict[str, Any]) -> None:
    """The operating log of a turn: the kind and its facts (codes, counts, ids).

    Facts never carry a message, an extract or a memory entry (ASS-37-A4);
    tests/guarantee/test_content_free_logs.py scans this log after a turn.
    """
    _turn_log.info("%s %s", kind, json.dumps(facts, sort_keys=True))


def _worker(
    inbox: DbInbox, llm: ModelClient, capability: CapabilityCheck, routes: CatalogRoutes
) -> Worker:
    """The processing of conversation events (spec 10.2), for every person (ASS-01).

    What is the same for every person comes from the environment; the person,
    her account in the channel and her roles come from each signed event, and
    each person gets a runtime of her own (`PersonRuntimes`).
    """
    import asyncpg  # noqa: PLC0415

    from app.core.planner import ModelPlanner  # noqa: PLC0415
    from app.core.stops import StopTarget, stop_check  # noqa: PLC0415
    from app.db.mutes import DbMutes  # noqa: PLC0415
    from app.db.shared import DbShared  # noqa: PLC0415
    from app.db.stops import DbStopRegistry  # noqa: PLC0415
    from app.db.usage import DbUsage  # noqa: PLC0415
    from app.models.sensitive import flagged  # noqa: PLC0415
    from app.services.core_worker import (  # noqa: PLC0415
        HttpChannelSender,
        PersonRuntimes,
        Runtime,
    )

    planner_alias, reader_alias = routes.planner, routes.reader_alias
    from app.security_profile import registry_tls  # noqa: PLC0415

    # Refused at the start what the security profile forbids for the registry.
    tls = registry_tls(os.environ) if os.environ.get("ASSIST_CONNECT_URL") else None
    base = _assistant_base(connected=tls is not None)
    registry: list[DbStopRegistry] = []
    # The channel the core answers in: the web workplace unless a bridge is set.
    channel = os.environ.get("ASSIST_CHANNEL", "web")

    async def stored(target: StopTarget) -> frozenset[str]:
        try:
            if not registry:
                registry.append(DbStopRegistry(await asyncpg.connect(_env("ASSIST_DB_DSN"))))
            return await registry[0].active_for(target)
        except Exception:
            registry.clear()  # a lost connection is made anew next time
            raise

    memory_policy, leaver_policy = retention_policies(os.environ)
    core_audit = AuditLog(writer=CORE_WRITER, store=audit_store(os.environ))
    # assist-api writes the journal line of each deletion of the core (ADR 0048).
    erasure = erasure_lines_from_env(os.environ)
    planner = ModelPlanner(llm, model=planner_alias)
    company_planner = planner.with_company if company_memory(os.environ) else None
    reader = reader_from_env(llm, reader_alias)
    mutes = DbMutes(_env("ASSIST_DB_DSN"))
    shared = DbShared(_env("ASSIST_DB_DSN"), actor="assist-core")
    usage = DbUsage(_env("ASSIST_DB_DSN"))
    history = None
    if channel == "web":
        from app.core.history import ChatHistory  # noqa: PLC0415
        from app.db.web_chat import DbWebChat  # noqa: PLC0415

        # The chat window's conversation, read with the role of assist-core (ADR 0040).
        history = ChatHistory(DbWebChat(_env("ASSIST_DB_DSN")))
    watch = watch_from_env(os.environ)

    gate = person_gate(os.environ)

    def runtime(cfg: AssistantConfig) -> Runtime:
        """The runtime of the event's person; everything personal is hers alone."""
        # Tools and workflows through the gate for this person; the tools are
        # asked for anew at every turn (ASS-28-A4).
        workflows, platform = gate.for_person(cfg.person, cfg.assistant) if gate else (None, None)
        # Before each step: the platform halt, the stops of the organisation and
        # the stop of the person's own assistant (F-ASS-29, ASS-34-A4, PLT-61).
        stops = stop_check(
            stored, watch, channel=channel, assistant=cfg.assistant, person=cfg.person
        )
        return Runtime(
            cfg,
            planner,
            reader,
            _workspace(cfg.person, tls),
            journal,
            stops=stops,
            routes=routes,
            mutes=mutes,
            shared=shared,
            sensitive=lambda text: flagged(llm, reader_alias, text),
            workflows=workflows,
            platform=platform,
            drafts=None,
            history=history,
            capability=capability,
            memory_policy=memory_policy,
            leaver_policy=leaver_policy,
            audit=core_audit,
            erasure=erasure,
            # A leaver's sessions at the identity provider end before the rows go.
            leave=gate.tools.leave if gate else None,
            # The sources of memory entries are checked through the gate (ADR 0046).
            source_check=platform,
            # Answered steps of the person as sums without the person (ADR 0056).
            usage=usage,
            company_planner=company_planner,
        )

    persons = PersonRuntimes(
        base,
        runtime,
        journal,
        # Events are taken only from the source the inlet checks the signature of.
        sources=frozenset({_env("ASSIST_INLET_SOURCE")}),
        audit=core_audit,
    )
    sender = HttpChannelSender(
        internal(_env("ASSIST_CHANNEL_URL"), 30),
        secret=_env("ASSIST_INLET_SECRET"),
    )
    return Worker(inbox, None, sender, journal, persons=persons, housekeeping=persons.retention)


def _core() -> FastAPI:
    token = os.environ.get("ASSIST_METRICS_TOKEN", "")
    if token and len(token) < 32:  # noqa: PLR2004
        raise SystemExit("ASSIST_METRICS_TOKEN must have at least 32 characters")
    # The ceiling is required: without it the core does not start (ASS-36-A2).
    ceiling_from_env(os.environ)
    inbox = DbInbox(_env("ASSIST_DB_DSN"))
    # Without a channel provider the core only stores events (as before M6).
    worker = capability = catch_up = None
    if os.environ.get("ASSIST_CHANNEL_URL"):
        routes = model_routes(os.environ)
        llm = model_client(os.environ, routes)
        capability = CapabilityCheck(llm)
        worker = _worker(inbox, llm, capability, routes)
        # "What did I miss?" in group rooms (ADR 0057): the reader's structured alias.
        catch_up = CatchUpModel(
            llm,
            model=alias_from_env(
                os.environ.get("ASSIST_READER_MODEL"),
                "ASSIST_READER_MODEL",
                STRUCTURED,
                "json_schema",
            ),
        )
    return core_app(
        inbox,
        secrets={_env("ASSIST_INLET_SOURCE"): _env("ASSIST_INLET_SECRET")},
        metrics=Metrics() if token else None,
        metrics_token=token or None,
        worker=worker,
        capability=capability,
        catch_up=catch_up,
    )


def _gate() -> FastAPI:
    """assist-gate: the gate as action provider; actions register with Flow 0002 (d)."""
    app = FastAPI(title="assist-gate", openapi_url=None, docs_url=None, redoc_url=None)

    async def refused(request: Request) -> Response:
        return JSONResponse({"code": "ASSIST-PROVIDER-ACTION"}, 404)

    app.add_api_route("/provider/{step}", refused, methods=["POST"])
    if os.environ.get("ASSIST_GRANT_KEY_DIR"):
        from app.auth.registry_grant import GateExchange, RegistryGrants  # noqa: PLC0415
        from app.auth.transit import sealer_from_env  # noqa: PLC0415
        from app.db.grant_lock import Pools  # noqa: PLC0415
        from app.db.registry_grants import DbGrantStore  # noqa: PLC0415
        from app.security_profile import grant_window_s  # noqa: PLC0415
        from app.services.gate_link import add_gate_routes  # noqa: PLC0415

        # A key file, or OpenBao Transit (required under kritis).
        sealer = sealer_from_env(os.environ)
        exchange = GateExchange(
            httpx.AsyncClient(timeout=10),
            _env("ASSIST_OIDC_ISSUER"),
            os.environ.get("ASSIST_GATE_CLIENT_ID", "assist-gate"),
            client_auth_from_env(os.environ, "ASSIST_GATE_CLIENT_KEY_FILE"),
            token_url=os.environ.get("ASSIST_OIDC_TOKEN_URL", ""),
            jwks_url=os.environ.get("ASSIST_OIDC_JWKS_URL", ""),
        )
        from app.auth.audit import GATE_WRITER, AuditLog  # noqa: PLC0415
        from app.auth.delegations import GateDelegations  # noqa: PLC0415
        from app.db.delegations import DbDelegationStore  # noqa: PLC0415

        # One writer for the whole gate: its rows are numbered without a gap.
        audit = AuditLog(writer=GATE_WRITER, store=audit_store(os.environ))
        # One lock per person over both tables of grants, on connections in common.
        pools = Pools(_env("ASSIST_DB_DSN"))
        # Delegations with declared purposes, granted on the page `assistant:delegation`
        # (ADR 0039); same seal and client, own rows.
        delegations = GateDelegations(DbDelegationStore(pools), sealer, exchange, audit=audit)
        # The persons' grants for the connection registry (ADR 0027); tools, workflows and
        # people take the delegation of a person who never gave one (ADR 0039).
        grants = RegistryGrants(
            DbGrantStore(pools),
            sealer,
            exchange,
            window_s=grant_window_s(os.environ),
            delegations=delegations,
        )
        from app.services.gate_flow import FlowLink, NoFlow  # noqa: PLC0415

        # Without Flow the gate lists nothing and answers a start neutrally (ASS-31-A4).
        flow: FlowLink | NoFlow = NoFlow()
        flow_url = flow_url_from_env(os.environ)
        if flow_url:
            from app.db.workflows import DbReleases  # noqa: PLC0415

            # Workflows of Flow with the person's token (ADR 0029), through Flow's
            # module relay at the address of the catalog entry `flow.runs` (ADR 0065).
            flow = FlowLink(
                httpx.AsyncClient(
                    base_url=flow_url,
                    timeout=30,
                    verify=ssl.create_default_context(
                        cafile=os.environ.get("ASSIST_FLOW_CA_FILE") or None
                    ),
                ),
                grants,
                DbReleases(_env("ASSIST_DB_DSN")),
                audience=os.environ.get("ASSIST_FLOW_AUDIENCE") or "flow",
                scope=os.environ.get("ASSIST_FLOW_SCOPE", ""),
            )
        tools = None
        catalog = tool_catalog({**os.environ, "ASSIST_GATE_URL": "self"})
        if catalog:
            from papaia_kit.catalog import ServicesReader  # noqa: PLC0415

            from app.core.catalog_tools import CatalogDirectory  # noqa: PLC0415
            from app.core.room_checks import RoomCheckLimit, per_minute_from_env  # noqa: PLC0415
            from app.db.room_checks import DbRoomChecks  # noqa: PLC0415
            from app.db.tools import DbToolStore  # noqa: PLC0415
            from app.db.usage import DbUsage  # noqa: PLC0415
            from app.services.gate_tools import PER_DAY, ToolLink  # noqa: PLC0415

            # Tool servers of the platform catalog with the person's token (ADR 0032).
            directory = CatalogDirectory(
                ServicesReader(catalog),
                client=os.environ.get("ASSIST_GATE_CLIENT_ID") or "assist-gate",
            )
            # Rights checks per room and minute, counted for all workers (ASS-22-A11);
            # a missing or wrong value stops the start.
            room_limit = RoomCheckLimit(
                DbRoomChecks(_env("ASSIST_DB_DSN")), per_minute_from_env(os.environ)
            )
            tools = ToolLink(
                directory,
                grants,
                DbToolStore(_env("ASSIST_DB_DSN")),
                http=lambda server: httpx.AsyncClient(
                    timeout=20, verify=tool_server_tls(server.ca_file, os.environ)
                ),
                per_day=int(os.environ.get("ASSIST_TOOL_CALLS_PER_DAY") or PER_DAY),
                # The signed context for servers that take it (ADR 0036).
                signer=context_signer(os.environ, ()),
                audit=audit,
                # Calls per catalog entry as sums without the person (ADR 0056).
                usage=DbUsage(_env("ASSIST_DB_DSN")),
                # The rights check per member of a group room (ADR 0054).
                delegations=delegations,
                # Gone only when a valid catalog no longer names the entry (ASS-28-A6).
                listed=directory.listed,
                room_limit=room_limit,
            )
        # The gate asks the emergency stops itself (FA-73): for the whole
        # installation and for the action. A lost connection is made anew; while
        # the stops cannot be read, the links refuse.
        stopped = _gate_stopped()
        if isinstance(flow, FlowLink):
            flow.stopped = stopped
        if tools is not None:
            tools.stopped = stopped
        # Rules on an occasion: the archive with the person's delegation (ADR 0047).
        occasions = _occasion_link(tools, delegations, exchange)
        add_gate_routes(
            app,
            grants,
            {
                "assist-core": _env("ASSIST_GATE_CORE_SECRET"),
                "assist-api": _env("ASSIST_GATE_API_SECRET"),
            },
            flow=flow,
            tools=tools,
            delegations=delegations,
            occasions=occasions,
            people=people_link(os.environ, grants),
        )
    return app


def _occasion_link(tools: Any, delegations: Any, exchange: Any) -> Any:
    """The archive for rules on an occasion; only with the tool servers of the catalog."""
    if tools is None:
        return None
    from app.services.gate_occasions import OccasionLink  # noqa: PLC0415

    return OccasionLink(tools, delegations, exchange)


def _gate_stopped() -> Callable[[str], Awaitable[bool]]:
    """Whether the gate is held for an action: the stops in assist-db and the platform halt.

    The halt needs no database (PLT-61-A2); a lost connection is made anew, and
    while the stops cannot be read the gate refuses (FA-73).
    """
    from app.core.stops import stop_check  # noqa: PLC0415

    stop_reg: list[Any] = []

    async def stored(target: Any) -> frozenset[str]:
        import asyncpg  # noqa: PLC0415

        from app.db.stops import DbStopRegistry  # noqa: PLC0415

        try:
            if not stop_reg:
                stop_reg.append(DbStopRegistry(await asyncpg.connect(_env("ASSIST_DB_DSN"))))
            return frozenset(await stop_reg[0].active_for(target))
        except Exception:
            stop_reg.clear()
            raise

    held = stop_check(stored, watch_from_env(os.environ), channel="", assistant="")

    async def stopped(action: str) -> bool:
        return bool(await held(action))

    return stopped


def stop_settings(env: Mapping[str, str]) -> dict[str, Any]:
    """The stops of assist-api (FA-73, F-ASS-29) and the platform halt (PLT-61).

    The stops in assist-db hold for notifications, for due reminders and for
    the chat window too. A lost connection is made anew; while they cannot be
    read, nothing is shown and nothing goes to the core. REST sets and lifts
    them there, on a connection of its own.
    """
    out: dict[str, Any] = {"halt": watch_from_env(env)}
    if not env.get("ASSIST_DB_DSN"):
        return out
    from app.db.stops import DbStopRegistry, LazyStopStore  # noqa: PLC0415

    dsn = env["ASSIST_DB_DSN"]
    stop_reg: list[Any] = []

    async def stored_stops(target: Any) -> frozenset[str]:
        import asyncpg  # noqa: PLC0415

        try:
            if not stop_reg:
                stop_reg.append(DbStopRegistry(await asyncpg.connect(dsn)))
            return frozenset(await stop_reg[0].active_for(target))
        except Exception:
            stop_reg.clear()
            raise

    return {**out, "stored_stops": stored_stops, "stop_store": LazyStopStore(dsn)}


def people_link(env: Mapping[str, str], grants: Any) -> Any:
    """The core's people lookup with the person's token (RE-51, ADR 0054); None without it."""
    if not env.get("ASSIST_PEOPLE_URL"):
        return None
    from papaia_kit.names import exchange_scope  # noqa: PLC0415

    from app.services.gate_rooms import PEOPLE_AUDIENCE, PeopleLink  # noqa: PLC0415

    grants.allow(PEOPLE_AUDIENCE, exchange_scope(PEOPLE_AUDIENCE))
    return PeopleLink(internal(env["ASSIST_PEOPLE_URL"], 10), grants)


def installation_from_env(audit: Callable[[dict[str, Any]], None] | None = None) -> Installation:
    """Levels from 4 need a planner model that passed the fitness check (AR-14, SE-25).

    The recorded runs of `ASSIST_PLANNER_MODEL` under `ASSIST_FITNESS_DIR` decide;
    without them the model counts as not fit.
    """
    model = os.environ.get("ASSIST_PLANNER_MODEL", "")
    results = os.environ.get("ASSIST_FITNESS_DIR", "")
    fit = bool(model and results) and evaluate(model, Path(results)).fit
    shared = None
    if os.environ.get("ASSIST_DB_DSN"):
        from app.db.shared import DbShared  # noqa: PLC0415

        # Settings, memory and the chat's journal shared with assist-core (ADR 0019).
        shared = DbShared(os.environ["ASSIST_DB_DSN"], actor="assist-api")
    chat_args: dict[str, Any] = {}
    if os.environ.get("ASSIST_DB_DSN"):
        from app.db.channel_tests import DbChannelTests  # noqa: PLC0415
        from app.db.usage import DbUsage  # noqa: PLC0415

        # Usage sums without persons, read by the administration (ADR 0056).
        chat_args["usage"] = DbUsage(os.environ["ASSIST_DB_DSN"])
        # The count of test messages of My area survives a restart (MF-12).
        chat_args["channel_tests"] = DbChannelTests(os.environ["ASSIST_DB_DSN"])
    if os.environ.get("ASSIST_CORE_URL") and os.environ.get("ASSIST_INLET_SECRET"):
        from app.channels.web import HttpCoreInlet  # noqa: PLC0415
        from app.db.persons import DbPersons  # noqa: PLC0415
        from app.db.web_chat import DbWebChat  # noqa: PLC0415

        # The chat window as channel provider of the web workplace (ADR 0020).
        secret = os.environ["ASSIST_INLET_SECRET"]
        # Merge, never reassign: the usage store from the database stays (DS-06, ADR 0056).
        chat_args |= {
            "chat": DbWebChat(_env("ASSIST_DB_DSN")),
            # Notices may name a person who never signed in (ASS-03).
            "persons": DbPersons(_env("ASSIST_DB_DSN")),
            "core": HttpCoreInlet(
                internal(os.environ["ASSIST_CORE_URL"], 10),
                secret=secret,
            ),
            "channel_secret": secret,
            "assistant_account": os.environ.get("ASSIST_ASSISTANT_ID", "fido"),
        }
        # "What did I miss?" asks the core, which holds the model key (ADR 0057).
        chat_args["catch_up"] = chat_args["core"].catch_up
    if os.environ.get("ASSIST_CONNECT_URL"):
        from app.connectors.connect import HttpPersonConnections  # noqa: PLC0415

        # Page "Connections": the person's accounts in the registry (ADR 0020).
        from app.security_profile import registry_tls  # noqa: PLC0415

        chat_args["connections"] = HttpPersonConnections(
            httpx.AsyncClient(
                base_url=os.environ["ASSIST_CONNECT_URL"],
                timeout=10,
                verify=registry_tls(os.environ),
            )
        )
    if os.environ.get("ASSIST_GATE_URL"):
        from app.api.registry_grant_flow import GrantFlow  # noqa: PLC0415
        from app.services.gate_link import GateClient  # noqa: PLC0415

        # The person grants Assist their own sign-in for the registry (ADR 0027).
        chat_args["registry_grant"] = GrantFlow(
            GateClient(
                internal(os.environ["ASSIST_GATE_URL"], 10),
                caller="assist-api",
                secret=_env("ASSIST_GATE_API_SECRET"),
            ),
            issuer=_env("ASSIST_OIDC_ISSUER"),
            client_id=os.environ.get("ASSIST_GATE_CLIENT_ID", "assist-gate"),
            public_url=_env("ASSIST_PUBLIC_URL"),
        )
        from app.api.approvals import Approvals  # noqa: PLC0415

        # The identity provider asks the person for a tap here (CIBA).
        chat_args["approvals"] = Approvals(
            httpx.AsyncClient(timeout=10),
            issuer=_env("ASSIST_OIDC_ISSUER"),
            gate_client=os.environ.get("ASSIST_GATE_CLIENT_ID", "assist-gate"),
            token_url=os.environ.get("ASSIST_OIDC_TOKEN_URL", ""),
            jwks_url=os.environ.get("ASSIST_OIDC_JWKS_URL", ""),
        )
        if os.environ.get("ASSIST_PLATFORM_CATALOG"):
            from app.api.delegation_flow import DelegationFlow  # noqa: PLC0415
            from app.auth.platform_catalog import CatalogFile  # noqa: PLC0415

            # Grant page `assistant:delegation` of the holder assist-gate (ADR 0039):
            # return addresses and the lifetime from the platform catalog.
            chat_args["delegation"] = DelegationFlow(
                chat_args["registry_grant"].gate,
                issuer=_env("ASSIST_OIDC_ISSUER"),
                client_id=os.environ.get("ASSIST_GATE_CLIENT_ID", "assist-gate"),
                public_url=_env("ASSIST_PUBLIC_URL"),
                catalog=CatalogFile(os.environ["ASSIST_PLATFORM_CATALOG"]),
                audit=audit,
            )
        if flow_start_enabled(os.environ):
            # Page "Workflows": the administration releases workflows (ADR 0029).
            chat_args["workflow_gate"] = chat_args["registry_grant"].gate
        if tool_catalog(os.environ):
            # Pages "Tools" and "Tool servers" (ADR 0032).
            chat_args["tool_gate"] = chat_args["registry_grant"].gate
            # Reminders on an occasion ask the archive through the gate (ADR 0047).
            chat_args["occasion_gate"] = chat_args["registry_grant"].gate
    chat_args |= flow_notice_settings(os.environ) | room_settings(os.environ, chat_args)
    chat_args |= studio_notice_settings(os.environ, flow_key=chat_args["flow_notice_secret"])
    chat_args |= reminder_settings(os.environ)
    chat_args |= stop_settings(os.environ)
    chat_args |= personal_area_settings(os.environ)
    chat_args |= retention_settings(os.environ)
    from app.shell import PlatformCatalog, branding_from_env  # noqa: PLC0415

    catalog_file = os.environ.get("ASSIST_PLATFORM_CATALOG", "")
    platform = PlatformCatalog(catalog_file) if catalog_file else None
    refs = _ref_check(platform, chat_args.get("tool_gate"))

    return Installation(
        ceilings=flow_ceilings(os.environ)[0],
        limits=Limits(flow=flow_ceilings(os.environ)[1], model_fit=fit),
        shared=shared,
        platform=platform,
        branding=branding_from_env(os.environ),
        installation_name=installation_name(os.environ),
        **chat_args,
        **delivery_settings(os.environ, refs=refs),
    )


def _ref_check(platform: Any, gate: Any) -> Any:
    """A linked source is delivered only after the gate's check (ASS-17); None without both."""
    if platform is None or gate is None:
        return None
    from app.services.gate_refs import GateRefCheck  # noqa: PLC0415

    return GateRefCheck(gate, platform.get)


SMTP_PORT = 587


def _https_origin(name: str, raw: str) -> str:
    from urllib.parse import urlsplit  # noqa: PLC0415

    parts = urlsplit(raw)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.query:
        raise SystemExit(f"{name} must be an https address with a host and nothing after the path")
    return raw.rstrip("/")


def _prefs_origin(env: Mapping[str, str]) -> str:
    """The address of the preference store (`ASSIST_PREFS_URL`).

    On the platform the store is the core service `prefs`, reached on the
    attached network at `http://prefs:8080`; it offers no TLS. Plain http is
    therefore taken for a service name without a dot only, never for another
    host, and never under the security profile `kritis`.
    """
    from urllib.parse import urlsplit  # noqa: PLC0415

    from app.security_profile import profile_of  # noqa: PLC0415

    raw = env["ASSIST_PREFS_URL"]
    parts = urlsplit(raw)
    if parts.scheme == "http":
        host = parts.hostname or ""
        service = re.fullmatch(r"[a-z][a-z0-9-]{0,62}", host) is not None
        if not service or parts.username or parts.query or parts.fragment:
            raise SystemExit(
                "ASSIST_PREFS_URL must be https, or http only for a service name on the"
                " platform network such as http://prefs:8080"
            )
        if profile_of(env) == "kritis":
            raise SystemExit("ASSIST_PREFS_URL: kritis needs the preference store over https")
        return raw.rstrip("/")
    return _https_origin("ASSIST_PREFS_URL", raw)


def installation_name(env: Mapping[str, str]) -> str:
    """`ASSIST_INSTALLATION_NAME`, the name mails and test messages give; empty: papAIa.

    A value that does not fit stops the start.
    """
    name = env.get("ASSIST_INSTALLATION_NAME", "") or "papAIa"
    if len(name) > 80 or not name.isprintable():  # noqa: PLR2004
        raise SystemExit("ASSIST_INSTALLATION_NAME must be at most 80 printable characters")
    return name


def delivery_settings(env: Mapping[str, str], *, refs: Any = None) -> dict[str, Any]:
    """Delivery by the person's preference (F-ASS-15, ADR 0053).

    `ASSIST_PREFS_URL` (on the platform `http://prefs:8080`) with
    `ASSIST_NOTIFY_CLIENT_KEY_FILE` reads the preference as `svc-assist-notify`
    (`ASSIST_NOTIFY_CLIENT_ID`, private_key_jwt); without the address, and while
    the key is missing, every reminder goes to the chat window. `refs` checks a
    linked source at the gate before it is delivered; without it every reference
    shows the fixed notice (ASS-17). `ASSIST_SMTP_HOST` (port `ASSIST_SMTP_PORT`,
    empty: 587) with `ASSIST_MAIL_FROM` makes mail a channel; the sender name is
    `ASSIST_INSTALLATION_NAME`. Values that do not fit stop the start.
    """
    from app.core.delivery import Delivery, MemoryAddresses, mail_settings  # noqa: PLC0415
    from app.services.notify import HttpPrefs, SmtpMailer  # noqa: PLC0415

    out: dict[str, Any] = {"refs": refs}
    addresses = MemoryAddresses({})
    if env.get("ASSIST_PREFS_URL"):
        refuse_client_secret(env, "ASSIST_NOTIFY_CLIENT_KEY_FILE")
        out["prefs"] = HttpPrefs(
            httpx.AsyncClient(timeout=10),
            base_url=_prefs_origin(env),
            token_url=_env("ASSIST_OIDC_TOKEN_URL"),
            issuer=_env("ASSIST_OIDC_ISSUER"),
            client_id=env.get("ASSIST_NOTIFY_CLIENT_ID") or "svc-assist-notify",
            key_file=_env("ASSIST_NOTIFY_CLIENT_KEY_FILE"),
        )
    if env.get("ASSIST_SMTP_HOST"):
        from email.errors import HeaderParseError  # noqa: PLC0415
        from email.headerregistry import Address  # noqa: PLC0415

        port = env.get("ASSIST_SMTP_PORT", "") or str(SMTP_PORT)
        if not port.isdigit() or not 0 < int(port) < 65536:  # noqa: PLR2004
            raise SystemExit("ASSIST_SMTP_PORT must be a port number")
        sender = _env("ASSIST_MAIL_FROM")
        try:
            Address(addr_spec=sender)
        except (HeaderParseError, ValueError, IndexError):
            raise SystemExit("ASSIST_MAIL_FROM must be a mail address") from None
        name = installation_name(env)
        public = _https_origin("ASSIST_PUBLIC_URL", _env("ASSIST_PUBLIC_URL"))
        from app.core.personal_settings import area_url  # noqa: PLC0415

        try:
            me = area_url(env.get("ASSIST_ME_URL", "")).rstrip("/")
        except ValueError as exc:
            raise SystemExit(f"ASSIST_ME_URL: {exc}") from None
        # The kit's mail links to the notifications in My area (ASS-42-A6): without
        # My area there is no preference store either, so mail is never a channel.
        if me:
            try:
                out["mail"] = mail_settings(name, sender, f"{public}/chat", f"{me}/notifications")
            except ValueError as exc:
                raise SystemExit(f"mail settings: {exc}") from None
            out["mailer"] = SmtpMailer(env["ASSIST_SMTP_HOST"], int(port))
            out["addresses"] = addresses
    return {"addresses": addresses, "delivery": Delivery(**out)}


MAX_ACTIVE_BOUNDS = (1, 500)


def room_settings(env: Mapping[str, str], chat_args: Mapping[str, Any]) -> dict[str, Any]:
    """Group rooms of the chat window in assist-db (ADR 0054), with memory and reminders (ADR 0058).

    Rooms need assist-db; members are found through the core's people lookup
    at assist-gate (RE-51). The days room lines are kept come from
    `ASSIST_ROOM_LINES_DAYS` (1 to 365, empty: 90) and stop the start when
    they do not fit.
    """
    from app.core.group_rooms import KEEP_BOUNDS, KEEP_DAYS, GroupRooms  # noqa: PLC0415

    raw = env.get("ASSIST_ROOM_LINES_DAYS", "") or str(KEEP_DAYS)
    low, high = KEEP_BOUNDS
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise SystemExit(f"ASSIST_ROOM_LINES_DAYS must be a number from {low} to {high}")
    if not env.get("ASSIST_DB_DSN"):
        return {}
    from app.core.room_memory import RoomMemory  # noqa: PLC0415
    from app.core.room_reminders import RoomReminders  # noqa: PLC0415
    from app.db.room_extras import DbRoomMemory, DbRoomReminders  # noqa: PLC0415
    from app.db.rooms import DbRoomStore  # noqa: PLC0415

    grant = chat_args.get("registry_grant")
    dsn = env["ASSIST_DB_DSN"]
    rooms = GroupRooms(DbRoomStore(dsn), keep_days=int(raw))
    return {
        "rooms": rooms,
        "people": grant.gate if grant is not None else None,
        # Room memory and room reminders (ADR 0058); the check of sources is the
        # delivery's, set when the routes are registered.
        "room_memory": RoomMemory(rooms, DbRoomMemory(dsn)),
        "room_reminders": RoomReminders(rooms, DbRoomReminders(dsn)),
    }


def due_sources(raw: str) -> tuple[IPv4Network | IPv6Network, ...]:
    """The networks `/internal/due` answers to (`ASSIST_DUE_SOURCES`, comma separated).

    Empty: every peer that did not come through the proxy. A value that is not
    a network address stops the start.
    """
    if not raw.strip():
        return ()
    try:
        return tuple(ip_network(part.strip(), strict=True) for part in raw.split(","))
    except ValueError:
        raise SystemExit(
            "ASSIST_DUE_SOURCES must list networks such as 10.0.5.0/24, comma separated"
        ) from None


def reminder_settings(env: Mapping[str, str]) -> dict[str, Any]:
    """Reminders by time in assist-api (ADR 0041).

    The store is assist-db when `ASSIST_DB_DSN` is set. `ASSIST_DUE_SECRET` opens
    `/internal/due` for the due service; empty, the route does not exist. The
    networks of the due service (`ASSIST_DUE_SOURCES`), the zone
    (`ASSIST_TIMEZONE`) and the limit of open reminders per person
    (`ASSIST_REMINDERS_MAX_ACTIVE`, empty: 200), repeating reminders
    (`ASSIST_REMINDERS_RECURRING`, on or off, empty: on) and the days done and
    cancelled reminders are kept (`ASSIST_REMINDERS_KEEP_DAYS`, empty: 30) stop
    the start when they do not fit, as does the test clock in the product image.
    """
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError  # noqa: PLC0415

    from app.core.due_event import secret_of  # noqa: PLC0415
    from app.core.now import clock_from_env  # noqa: PLC0415
    from app.core.reminders import KEEP_BOUNDS, KEEP_DAYS, MAX_ACTIVE  # noqa: PLC0415

    out: dict[str, Any] = {"clock": clock_from_env(env)}
    zone = env.get("ASSIST_TIMEZONE", "") or "Europe/Berlin"
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise SystemExit("ASSIST_TIMEZONE must name a time zone such as Europe/Berlin") from None
    out["zone"] = zone
    raw = env.get("ASSIST_REMINDERS_MAX_ACTIVE", "") or str(MAX_ACTIVE)
    low, high = MAX_ACTIVE_BOUNDS
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise SystemExit(f"ASSIST_REMINDERS_MAX_ACTIVE must be a number from {low} to {high}")
    out["reminders_max_active"] = int(raw)
    recurring = env.get("ASSIST_REMINDERS_RECURRING", "") or "on"
    if recurring not in ("on", "off"):
        raise SystemExit("ASSIST_REMINDERS_RECURRING must be on or off")
    out["reminders_recurring"] = recurring == "on"
    keep = env.get("ASSIST_REMINDERS_KEEP_DAYS", "") or str(KEEP_DAYS)
    low, high = KEEP_BOUNDS
    if not keep.isdigit() or not low <= int(keep) <= high:
        raise SystemExit(f"ASSIST_REMINDERS_KEEP_DAYS must be a number from {low} to {high}")
    out["reminders_keep_days"] = int(keep)
    if env.get("ASSIST_DUE_SECRET"):
        try:
            out["due_secret"] = secret_of(env["ASSIST_DUE_SECRET"])
        except ValueError as exc:
            raise SystemExit(f"ASSIST_DUE_SECRET: {exc}") from None
    out["due_sources"] = due_sources(env.get("ASSIST_DUE_SOURCES", ""))
    out |= occasion_settings(env)
    if env.get("ASSIST_DB_DSN"):
        from app.db.reminders import DbReminders  # noqa: PLC0415

        out["reminders"] = DbReminders(env["ASSIST_DB_DSN"])
    return out


def occasion_settings(env: Mapping[str, str]) -> dict[str, Any]:
    """Reminders on an occasion in the archive (ADR 0047).

    `ASSIST_OCCASION_ARCHIVE` is the catalog id of the archive's tool server;
    empty, there are no such reminders. `ASSIST_OCCASION_CHECK_S` is the
    interval of checks in seconds (empty: 300).
    """
    from app.core.occasions import CATALOG_ID, CHECK_BOUNDS, CHECK_S  # noqa: PLC0415

    archive = env.get("ASSIST_OCCASION_ARCHIVE", "")
    if archive and not CATALOG_ID.fullmatch(archive):
        raise SystemExit("ASSIST_OCCASION_ARCHIVE must be the catalog id of a tool server")
    raw = env.get("ASSIST_OCCASION_CHECK_S", "") or str(CHECK_S)
    low, high = CHECK_BOUNDS
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise SystemExit(f"ASSIST_OCCASION_CHECK_S must be a number from {low} to {high}")
    return {"occasion_archive": archive, "occasion_check_s": int(raw)}


def personal_area_settings(env: Mapping[str, str]) -> dict[str, Any]:
    """Personal settings area of the platform (ADR 0035).

    `ASSIST_ME_URL` is the address the settings page links to; empty, there
    is no link. The export of a person needs assist-db; without it the data
    routes answer 503.
    """
    from app.core.personal_settings import area_url  # noqa: PLC0415

    try:
        me_url = area_url(env.get("ASSIST_ME_URL", ""))
    except ValueError as exc:
        raise SystemExit(f"ASSIST_ME_URL: {exc}") from None
    exporter = None
    dsn = env.get("ASSIST_DB_DSN", "")
    if dsn:

        async def exporter(person: str) -> dict[str, Any]:
            import asyncpg  # noqa: PLC0415

            from app.db.export import export_person  # noqa: PLC0415

            con = await asyncpg.connect(dsn)
            try:
                return await export_person(con, caller=person, person=person)
            finally:
                await con.close()

    return {"me_url": me_url, "exporter": exporter}


def flow_notice_settings(env: Mapping[str, str]) -> dict[str, Any]:
    """Notifications of Flow for the chat window (ADR 0034).

    Without `ASSIST_FLOW_NOTICE_SECRET`, or with its placeholder, nothing is
    taken. A secret or a console address that does not fit stops the start
    instead of being read as none.
    """
    from app.core.flow_notice import PLACEHOLDER, console_origin, secret_bytes  # noqa: PLC0415

    raw = env.get("ASSIST_FLOW_NOTICE_SECRET", "")
    try:
        secret = b"" if raw in ("", PLACEHOLDER) else secret_bytes(raw)
    except ValueError as exc:
        raise SystemExit(f"ASSIST_FLOW_NOTICE_SECRET: {exc}") from None
    try:
        console = console_origin(env.get("ASSIST_FLOW_CONSOLE_URL", ""))
    except ValueError as exc:
        raise SystemExit(f"ASSIST_FLOW_CONSOLE_URL: {exc}") from None
    return {"flow_notice_secret": secret, "flow_console": console}


def studio_notice_settings(env: Mapping[str, str], *, flow_key: bytes) -> dict[str, Any]:
    """Notices of Studio for the chat window (ADR 0069).

    Without `ASSIST_STUDIO_NOTICE_SECRET`, or with its placeholder, nothing is
    taken. Each sender has its own key (W-30): the key of Flow is refused. A
    key or a console address that does not fit stops the start.
    """
    from app.core.flow_notice import PLACEHOLDER, console_origin, secret_bytes  # noqa: PLC0415

    raw = env.get("ASSIST_STUDIO_NOTICE_SECRET", "")
    try:
        secret = b"" if raw in ("", PLACEHOLDER) else secret_bytes(raw)
    except ValueError as exc:
        raise SystemExit(f"ASSIST_STUDIO_NOTICE_SECRET: {exc}") from None
    if secret and secret == flow_key:
        raise SystemExit("ASSIST_STUDIO_NOTICE_SECRET: Studio needs its own key, not Flow's")
    try:
        console = console_origin(env.get("ASSIST_STUDIO_CONSOLE_URL", ""))
    except ValueError as exc:
        raise SystemExit(f"ASSIST_STUDIO_CONSOLE_URL: {exc}") from None
    return {"studio_notice_secret": secret, "studio_console": console}


ALLOWLIST_FILE = "/run/papaia/security/azp-allowlist.json"


def realm_from_env(env: Mapping[str, str]) -> tuple[RealmVerifier, KeyProvider, AuditLog]:
    """The kit's check chain of assist-api (F-ASS-02; security 1.12, 2.1).

    Keys from the realm's JWKS, the allow list of the realm sync
    (`ASSIST_AZP_ALLOWLIST`, the module's own sign-in client always; read again
    when the core replaces it, a missing or invalid file releases the own client
    alone), the signed revocation list of papaia-lifecycle in the folder the core
    mounts (`PAPAIA_REVOCATIONS_DIR`).
    """
    issuer = env.get("ASSIST_OIDC_ISSUER", "").rstrip("/")
    if not issuer:
        raise SystemExit("ASSIST_OIDC_ISSUER must be set")
    certs = env.get("ASSIST_OIDC_JWKS_URL") or f"{issuer}/protocol/openid-connect/certs"

    def fetch() -> object:
        # Short timeout: the key cache waits for it under its lock.
        r = httpx.get(certs, timeout=5)
        r.raise_for_status()
        return r.json()

    allowlist = AllowListFile(
        env.get("ASSIST_AZP_ALLOWLIST") or ALLOWLIST_FILE,
        own_client=env.get("ASSIST_WEB_CLIENT_ID") or AUDIENCE,
    )
    keys, audit = JwksCache(fetch), AuditLog(store=audit_store(env))
    revocations = loader_from_env(env).current
    try:
        chain = ReloadingChain(
            lambda released: realm_chain(
                issuer, keys, allowlist=released, revocations=revocations, audit=audit
            ),
            allowlist,
        )
    except ValueError as exc:
        # The kit takes only an https issuer without credentials or query.
        raise SystemExit(f"ASSIST_OIDC_ISSUER: {exc}") from None
    return RealmVerifier(chain, ended=EndedSessions()), keys, audit


def build(service: str) -> FastAPI:
    if service == "assist-api":
        issuer = _env("ASSIST_OIDC_ISSUER")
        verifier, keys, audit = realm_from_env(os.environ)
        signin = None
        if os.environ.get("ASSIST_WEB_CLIENT_ID"):
            client_id = _env("ASSIST_WEB_CLIENT_ID")
            session_rows: dict[str, Any] = {}
            if os.environ.get("ASSIST_DB_DSN"):
                from app.db.web_sessions import DbSessionRows  # noqa: PLC0415

                # The pages' sessions in assist-db; the browser holds an opaque id (ADR 0061).
                session_rows["session_rows"] = DbSessionRows(os.environ["ASSIST_DB_DSN"])
            signin = WebSignIn(
                issuer=issuer,
                client_id=client_id,
                client_auth=client_auth_from_env(os.environ, "ASSIST_WEB_CLIENT_KEY_FILE"),
                public_url=_env("ASSIST_PUBLIC_URL"),
                http=httpx.AsyncClient(timeout=10),
                token_url=os.environ.get("ASSIST_OIDC_TOKEN_URL", ""),
                **session_rows,
                backchannel=BackChannelLogout(
                    LogoutTokens(keys, issuer=issuer.rstrip("/"), client_id=client_id),
                    verifier.ended,
                    audit,
                ),
            )
        state = installation_from_env(audit)
        # One writer, one gapless sequence: the chain's rows and the person's own.
        state.audit = audit
        # Deletions and deliveries go to the erasure journal first (ADR 0048).
        state.erasure = eraser_from_env(os.environ, audit=audit)
        return with_audit_delivery(create_app(state, verifier, signin=signin), os.environ)
    if service == "assist-reader":
        max_class = env_class(os.environ)
        reader_alias = alias_from_env(
            os.environ.get("ASSIST_READER_MODEL"), "ASSIST_READER_MODEL", STRUCTURED, "json_schema"
        )
        return create_reader_app(model_client(os.environ), model=reader_alias, max_class=max_class)
    if service == "assist-core":
        return _core()
    if service == "assist-gate":
        return _gate()
    raise SystemExit(f"unknown service {service}; one of {', '.join(SERVICES)}")


def audit_store(env: Mapping[str, str]) -> Callable[[dict[str, Any]], None] | None:
    """Where the rows outside a transaction go besides the log: the outbox, with a database."""
    dsn = env.get("ASSIST_DB_DSN", "")
    if not dsn:
        return None
    from app.db.audit_queue import AuditQueue  # noqa: PLC0415

    return AuditQueue(dsn).put


def tool_server_tls(ca_file: str, env: Mapping[str, str]) -> ssl.SSLContext:
    """What the gate trusts at a tool server: the CA its catalog entry names.

    The catalog names one under `kritis` only. Otherwise the default trust store and the
    CA of the platform PKI count, which issues the certificates of the core's own
    servers (the document search answers with one in every profile).
    """
    context = ssl.create_default_context(cafile=ca_file or None)
    platform = env.get("ASSIST_FLOW_CA_FILE", "")
    if not ca_file and platform:
        context.load_verify_locations(cafile=platform)
    return context


def with_audit_delivery(app: FastAPI, env: Mapping[str, str]) -> FastAPI:
    """assist-api delivers the module's audit outbox to papaia-audit (GV-01, ADR 0051).

    One loop per module, in assist-api, with the audit client certificate the
    core issues for the source papaia-assist (`ASSIST_AUDIT_CLIENT_DIR`), not
    the one of the platform PKI, which papaia-audit refuses. Without the
    certificate assist-api starts all the same; the rows wait in the outbox,
    nothing is lost.
    """
    from app.db.audit_outbox import delivering_outbox  # noqa: PLC0415

    outbox = delivering_outbox(env)
    if outbox is None:
        return app
    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(running: FastAPI) -> AsyncIterator[Any]:
        stop = asyncio.Event()
        task = asyncio.create_task(outbox.run(stop))
        try:
            async with inner(running) as value:
                yield value
        finally:
            stop.set()
            await task

    app.router.lifespan_context = lifespan
    return app


def migrate_from_env() -> list[int]:
    """`assist-migrate`: one-shot schema step with the owner role before the services start.

    The password of each service role comes from `ASSIST_DB_PASSWORD_<ROLE>`; a changed
    value is set on the next run (key change, docs/operations.md). The missing migrations
    run in one transaction; a refusal or a failed migration ends the step with its reason
    and the database as it was, so the services, which wait for this step, do not start.
    """
    import asyncio  # noqa: PLC0415

    import asyncpg  # noqa: PLC0415

    from app.db import migrate as schema  # noqa: PLC0415

    passwords = {r: _env(f"ASSIST_DB_PASSWORD_{r.upper()}") for r in schema.ROLES}
    # Channel ids of an older installation as owners of memory entries (ASS-06-A3).
    persons = former_owners(os.environ.get("ASSIST_MIGRATE_OWNERS", ""))

    async def go() -> list[int]:
        con = await asyncpg.connect(_env("ASSIST_DB_OWNER_DSN"))
        try:
            applied = await schema.migrate(con, passwords)
            rekeyed = await schema.rekey_owners(con, persons)
            if any(rekeyed.values()):
                # Counts only; the governance chain holds the same row.
                print(f"rekeyed: {json.dumps(rekeyed, sort_keys=True)}")
            return applied
        finally:
            await con.close()

    try:
        return asyncio.run(go())
    except schema.MigrationError as exc:
        raise SystemExit(f"assist-migrate: {exc}") from None


MIGRATE_WRITER = "papaia-assist/assist-migrate"
CORE_WRITER = "papaia-assist/assist-core"
TRIGGERS = ("restore", "rollback", "recover-snapshot")


def erasure_replay_from_env(trigger: str) -> dict[str, Any]:
    """`assist-erasure-replay <trigger>`: the module action of `papaia-ctl` (ASS-19-A2, ADR 0048).

    Runs once after the database is back and before the services start; it
    applies the erasure journal after the position the database holds and
    answers counts only. A damaged, partial or unreadable journal exits
    non-zero, so the services do not start on a state that shows deleted data.
    """
    import asyncio  # noqa: PLC0415
    from datetime import UTC, datetime  # noqa: PLC0415

    from papaia_kit.erasure import JournalError, ReplayTrigger  # noqa: PLC0415

    from app.db.erasure import DbRestored  # noqa: PLC0415
    from app.ops.erasure import erasure_replay  # noqa: PLC0415

    if trigger not in TRIGGERS:
        raise SystemExit(f"trigger must be one of {', '.join(TRIGGERS)}")
    eraser = eraser_from_env(
        os.environ, audit=AuditLog(writer=MIGRATE_WRITER), writer=MIGRATE_WRITER
    )
    if eraser is None:
        raise SystemExit("erasure-replay needs the erasure journal: ASSIST_ERASURE_* is not set")
    target = DbRestored(_env("ASSIST_DB_OWNER_DSN")).target()
    try:
        result = asyncio.run(
            erasure_replay(eraser, target, trigger=ReplayTrigger(trigger), now=datetime.now(UTC))
        )
    except JournalError as exc:
        raise SystemExit(f"erasure-replay: {type(exc).__name__}") from None
    return {
        "applied": result.applied,
        "applied_seq": result.last_seq,
        "by_kind": dict(result.by_kind),
        "journal_behind": result.journal_behind,
    }


def post_restore_from_env() -> dict[str, int]:
    """`assist-post-restore`: the module action after `erasure-replay` (ASS-19-A4, ADR 0048)."""
    import asyncio  # noqa: PLC0415
    from datetime import UTC, datetime  # noqa: PLC0415

    from app.db.erasure import DbRestored  # noqa: PLC0415
    from app.ops.erasure import post_restore  # noqa: PLC0415

    restored = DbRestored(_env("ASSIST_DB_OWNER_DSN"))
    audit = AuditLog(writer=MIGRATE_WRITER)
    return asyncio.run(
        post_restore(restored, now=datetime.now(UTC), audit=audit, writer=MIGRATE_WRITER)
    )


def gate_key_from_env() -> bool | None:
    """`assist-gate-key`: one-shot step that makes the gate's master key before the gate starts.

    The key lies in the volume of `ASSIST_GRANT_KEY_DIR`; an existing key is kept. The add-on
    package runs this step on every start. When the gate takes its key from OpenBao
    (`ASSIST_GRANT_KEY_PROVIDER=openbao`, and always under `kritis`, where the gate refuses a
    key file), the step writes nothing and returns None.
    """
    from app.auth.sealed import create_key_file  # noqa: PLC0415
    from app.security_profile import ProfileError, profile_of  # noqa: PLC0415

    provider = os.environ.get("ASSIST_GRANT_KEY_PROVIDER", "") or "file"
    if provider not in ("file", "openbao"):
        raise SystemExit("ASSIST_GRANT_KEY_PROVIDER must be file or openbao")
    try:
        kritis = profile_of(os.environ) == "kritis"
    except ProfileError as exc:
        raise SystemExit(f"PAPAIA_SECURITY_PROFILE: {exc}") from None
    if provider == "openbao" or kritis:
        return None
    try:
        return create_key_file(f"{_env('ASSIST_GRANT_KEY_DIR')}/master.key")
    except (OSError, ValueError) as exc:
        raise SystemExit(f"ASSIST_GRANT_KEY_DIR: {exc}") from None


def _client_key_dirs(*, all_required: bool = True) -> dict[str, str]:
    """The key folder of each client, by client id (ASS-39-A1); only the set ones if not all."""
    if all_required:
        return {
            "assist-api": _env("ASSIST_WEB_CLIENT_KEY_DIR"),
            "assist-gate": _env("ASSIST_GATE_CLIENT_KEY_DIR"),
        }
    found = {
        "assist-api": os.environ.get("ASSIST_WEB_CLIENT_KEY_DIR", ""),
        "assist-gate": os.environ.get("ASSIST_GATE_CLIENT_KEY_DIR", ""),
    }
    return {client: folder for client, folder in found.items() if folder}


def client_keys_from_env() -> dict[str, str]:
    """`assist-keys`: the gate's master key and the key pair of each client set (ASS-39-A1).

    The client keys are EC P-256, made once in the client's own volume (mode 0600) next
    to their public JWK set; an existing key is kept. A client whose folder is not set is
    left to its own step: the key of assist-api is made by `assist-api-key`, as the
    account assist-api runs as (ADR 0048, addendum 2026-11-30). Returns what happened per
    key.
    """
    from app.auth.client_key import ClientKeyError, create_client_key  # noqa: PLC0415

    folders = _client_key_dirs(all_required=False)
    if not folders:
        raise SystemExit("ASSIST_WEB_CLIENT_KEY_DIR or ASSIST_GATE_CLIENT_KEY_DIR must be set")
    made = gate_key_from_env()
    states = {"master key": "not used (openbao)" if made is None else "created" if made else "kept"}
    for client, folder in folders.items():
        try:
            states[client] = "created" if create_client_key(folder) else "kept"
        except (OSError, ClientKeyError) as exc:
            raise SystemExit(f"key of {client} in {folder}: {exc}") from None
    return states


def api_key_from_env() -> dict[str, str]:
    """`assist-api-key`: the key pair of assist-api alone, made as the account it runs as.

    assist-api writes the module's erasure journal, which the core binds as a file of the
    account that owns the configuration; the service runs as that account and so does
    the step that makes its key (mode 0600 in `ASSIST_WEB_CLIENT_KEY_DIR`).
    """
    from app.auth.client_key import ClientKeyError, create_client_key  # noqa: PLC0415

    folder = _env("ASSIST_WEB_CLIENT_KEY_DIR")
    try:
        return {"assist-api": "created" if create_client_key(folder) else "kept"}
    except (OSError, ClientKeyError) as exc:
        raise SystemExit(f"key of assist-api in {folder}: {exc}") from None


def client_jwks_from_env() -> dict[str, str]:
    """`assist-client-jwks`: hand each client's public JWK set to the core (manifest client_keys).

    Reads `<ASSIST_*_CLIENT_KEY_DIR>/client.jwks.json`, checks that it holds public signing
    keys only and writes `<ASSIST_CLIENT_JWKS_DIR>/<client>.jwks.json` (0644) through a
    temporary file and a rename; the core's realm sync registers it at the client.
    """
    from app.auth.client_key import JWKS_FILE, ClientKeyError, publish_jwks  # noqa: PLC0415

    out = _env("ASSIST_CLIENT_JWKS_DIR")
    states = {}
    for client, folder in _client_key_dirs().items():
        try:
            written = publish_jwks(Path(folder) / JWKS_FILE, out, client)
        except (OSError, ClientKeyError) as exc:
            raise SystemExit(f"public key of {client}: {exc}") from None
        states[client] = "written" if written else "unchanged"
    return states


def erasure_trigger(argv: list[str], env: Mapping[str, str]) -> str:
    """The trigger of `assist-erasure-replay`: the argument, else `PAPAIA_ERASURE_TRIGGER`.

    The core runs the reserved action with the service and fixed arguments of the
    manifest and names the trigger in the environment (contract generation 14). A
    missing or unknown trigger stops before anything is read.
    """
    trigger = argv[2] if len(argv) == 3 else env.get("PAPAIA_ERASURE_TRIGGER", "")  # noqa: PLR2004
    if trigger not in TRIGGERS:
        raise SystemExit(f"erasure-replay: the trigger must be one of {', '.join(TRIGGERS)}")
    return trigger


# The restore actions run in the container of assist-migrate (manifest `actions`, contract
# generation 14) and reach the database with its certificate (ADR 0037, ADR 0048).
ACTION_PKI = {"assist-erasure-replay": "assist-migrate", "assist-post-restore": "assist-migrate"}


def _use_pki(service: str) -> ServicePki | None:
    """Database URLs with verify-full and the internal TLS context of `service` (ADR 0037)."""
    with_pki = (*SERVICES, "assist-timer", "assist-migrate")
    name = ACTION_PKI.get(service, service)
    try:
        pki = service_pki(os.environ, name) if name in with_pki else None
        os.environ.update(with_database_tls(os.environ, pki))
    except PkiError as exc:
        raise SystemExit(f"PAPAIA_PKI_DIR: {exc}") from None
    if pki is not None:
        _INTERNAL_TLS[:] = [pki.client_context()]
    return pki


# Processes that run on; every other name is a one-shot step.
RUNNING = (*SERVICES, "assist-timer")


def main() -> int:  # noqa: C901, PLR0911 - one branch per one-shot step
    # A one-shot step prints its result, which the core or the operator reads.
    logs.setup(audit_to_stdout=len(sys.argv) == 2 and sys.argv[1] in RUNNING)  # noqa: PLR2004
    if len(sys.argv) in (2, 3) and sys.argv[1] == "assist-erasure-replay":  # noqa: PLR2004
        # The module action of papaia-ctl, with the command that calls it (ADR 0048).
        trigger = erasure_trigger(sys.argv, os.environ)
        _use_pki(sys.argv[1])
        print(json.dumps(erasure_replay_from_env(trigger), sort_keys=True))
        return 0
    if len(sys.argv) != 2:  # noqa: PLR2004
        names = "|".join(
            (
                *SERVICES,
                "assist-timer",
                "assist-migrate",
                "assist-post-restore",
                "assist-gate-key",
                "assist-keys",
                "assist-api-key",
                "assist-client-jwks",
                "assist-context-jwks",
            )
        )
        print(f"usage: python -m app.services.main <{names}>", file=sys.stderr)
        print(
            f"       python -m app.services.main assist-erasure-replay [<{'|'.join(TRIGGERS)}>]",
            file=sys.stderr,
        )
        return 2
    service = sys.argv[1]
    pki = _use_pki(service)
    if service == "assist-migrate":
        from app.db.migrate import migrations  # noqa: PLC0415

        applied = migrate_from_env()
        # A second run prints `applied: []` (ASS-41-A3).
        print(f"applied: {applied}; schema: {migrations()[-1][0]}")
        return 0
    if service == "assist-post-restore":
        print(json.dumps(post_restore_from_env(), sort_keys=True))
        return 0
    if service == "assist-timer":
        from app.timer.main import serve  # noqa: PLC0415

        # The due service: no web server, no token (ADR 0041).
        return serve(os.environ, verify=_INTERNAL_TLS[0] if _INTERNAL_TLS else True)
    if service == "assist-gate-key":
        made = gate_key_from_env()
        state = "not used (openbao)" if made is None else "created" if made else "kept"
        print(f"master key: {state}")
        return 0
    if service in ("assist-keys", "assist-api-key", "assist-client-jwks"):
        step = {
            "assist-keys": client_keys_from_env,
            "assist-api-key": api_key_from_env,
            "assist-client-jwks": client_jwks_from_env,
        }[service]
        steps = step()
        print("; ".join(f"{name}: {state}" for name, state in steps.items()))
        return 0
    if sys.argv[1] == "assist-context-jwks":
        # The public key set for the servers that check the context (ADR 0036).
        signer = context_signer(os.environ, ())
        if signer is None:
            raise SystemExit("ASSIST_CONTEXT_KEY_FILE must be set")
        print(json.dumps(signer.jwks(), indent=2))
        return 0
    # uvicorn raises SIGTERM once more after it has stopped. The default would end the
    # process there; an exit runs what follows.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        return serve_app(service, build(service), pki)
    finally:
        from app.db.audit_queue import close_all  # noqa: PLC0415

        close_all()


def serve_app(service: str, app: FastAPI, pki: ServicePki | None) -> int:
    """Serve one service until the process is told to stop."""
    if service == "assist-api":
        return serve_api(app, pki, os.environ)
    if pki is None:
        uvicorn.run(app, host="0.0.0.0", port=8080, log_level="warning")  # noqa: S104
        return 0
    try:
        config = TlsConfig(app, pki, host="0.0.0.0", port=8080, log_level="warning")  # noqa: S104
    except PkiError as exc:
        raise SystemExit(f"PAPAIA_PKI_DIR: {exc}") from None
    uvicorn.Server(config).run()
    return 0


class TlsConfig(uvicorn.Config):
    """The server's settings with the TLS context of the PKI, reloaded in place (ADR 0037)."""

    def __init__(self, app: FastAPI, pki: ServicePki, **kwargs: Any) -> None:
        self.context = pki.server_context()
        pair = pki.server_pair
        assert pair is not None  # noqa: S101 - server_context refuses otherwise
        super().__init__(app, ssl_certfile=str(pair[0]), ssl_keyfile=str(pair[1]), **kwargs)

    def load(self) -> None:
        super().load()
        # The same context object the PKI reloads in place: new handshakes get new files.
        self.ssl = self.context


API_PORT = 8080
API_INTERNAL_PORT = 8081


def api_listeners(pki: ServicePki | None, env: Mapping[str, str]) -> dict[int, bool]:
    """The ports of assist-api and whether each speaks TLS.

    8080 is the way in from the core's reverse proxy and catalog. They speak TLS
    to a module only under `kritis` and plain HTTP under `standard`, while the
    core hands over `PAPAIA_PKI_DIR` in every profile; so 8080 follows the
    profile. The Assistant's own services reach assist-api on 8081, with TLS
    whenever the platform PKI is there (ADR 0037).
    """
    from app.security_profile import ProfileError, profile_of  # noqa: PLC0415

    try:
        kritis = profile_of(env) == "kritis"
    except ProfileError as exc:
        raise SystemExit(f"PAPAIA_SECURITY_PROFILE: {exc}") from None
    tls = pki is not None
    return {API_PORT: tls and kritis, API_INTERNAL_PORT: tls}


def serve_api(app: FastAPI, pki: ServicePki | None, env: Mapping[str, str]) -> int:
    """assist-api: one application on both listeners of `api_listeners`."""
    host = "0.0.0.0"  # noqa: S104 - the container's own address, reached by service name
    configs: list[uvicorn.Config] = []
    try:
        for port, tls in api_listeners(pki, env).items():
            settings: dict[str, Any] = {
                "host": host,
                "port": port,
                "lifespan": "off",
                "log_level": "warning",
            }
            if tls and pki is not None:
                configs.append(TlsConfig(app, pki, **settings))
            else:
                configs.append(uvicorn.Config(app, **settings))
    except PkiError as exc:
        raise SystemExit(f"PAPAIA_PKI_DIR: {exc}") from None
    asyncio.run(serve_together(app, configs))
    return 0


class Listener(uvicorn.Server):
    """One of several listeners of a process: the process takes SIGTERM and SIGINT.

    uvicorn installs its own handlers while it serves and re-raises the signal
    once it has stopped; with two servers in one process the second would put
    back the default handler and end the process before the other has stopped.
    """

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


async def serve_together(
    app: FastAPI, configs: Sequence[uvicorn.Config], stop: asyncio.Event | None = None
) -> None:
    """Serve `app` on every listener under one lifespan.

    The lifespan starts before the first listener opens and ends after the last
    one closed; the first listener that ends, or `stop` (by default SIGTERM or
    SIGINT), ends them all.
    """
    servers = [Listener(config) for config in configs]
    if stop is None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)
    async with app.router.lifespan_context(app):
        serving = [asyncio.create_task(server.serve()) for server in servers]
        stopping = asyncio.create_task(stop.wait())
        await asyncio.wait({*serving, stopping}, return_when=asyncio.FIRST_COMPLETED)
        for server in servers:
            server.should_exit = True
        await asyncio.gather(*serving)
        stopping.cancel()


if __name__ == "__main__":
    raise SystemExit(main())
