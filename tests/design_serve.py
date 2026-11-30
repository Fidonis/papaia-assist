"""Serve the assistant's pages with stand-ins, for the kit's browser checks.

`pk-conform --design` (and the screenshots of a pull request) need the pages in
a browser with a signed-in person. This runs assist-api on 127.0.0.1 with the
stand-ins of the tests: the catalog of the kit's reference system with its test
branding and logo (contract/shell/inputs), one room with a second member, the
tool servers and workflows of the page tests and the delegation page. Anna is
signed in with a session token drawn for this run only and kept in the
Playwright storage state; the token grants nothing outside this process. It is
a test tool: the address is the loopback only.

Anna carries the role `assist-admin` here as well, so that the administration's
pages (workflows, tool servers) are checked in the same run.

For the browser journeys (tests/browser/journeys.mjs, scripts/browser-check.sh)
it also signs in Dora, who has never written to the assistant (first use,
`--fresh-state`), and, with `--deliver-on FILE`, delivers a reminder into
Anna's window each time FILE appears, as the due service does, and removes FILE.

Usage:
  uv run --locked python tests/design_serve.py --port PORT --storage-state FILE --pages FILE

The process serves until it is stopped. Once the pages answer, the storage
state and the list of addresses to check (one per page of ui/pages.yaml that has
a path) are written.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import uvicorn
import yaml
from fastapi import FastAPI
from papaia_kit import contract_dir
from standins.connect import StandInPersonRegistry
from standins.keycloak import client_auth

from app import states
from app.api.app import create_app
from app.api.auth import AuthError, Caller, StaticVerifier
from app.api.delegation_flow import DelegationFlow
from app.api.sessions import TokenSet
from app.api.signin import WebSignIn
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.auth.platform_catalog import CatalogFile
from app.channels.web import MemoryWebChat
from app.core.group_rooms import GroupRooms, MemoryRoomStore
from app.core.room_memory import MemoryRoomMemory, RoomMemory
from app.core.room_reminders import MemoryRoomReminders, RoomReminders
from app.shell import PlatformCatalog

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
# Lifetime of the run's sessions: one browser run over every page.
RUN_S = 3600
PERSON = "anna"
MESSAGES: tuple[tuple[str, dict[str, str]], ...] = (
    (states.INTEGRATION_STOPPED, {"integration": "Firmenwiki"}),
    (states.INTEGRATION_NOT_RELEASED, {"integration": "Firmenwiki"}),
    (states.DELEGATION_EXPIRED, {}),
    (states.MAIL_NOT_SET_UP, {}),
    (states.REMINDER_LIMIT, {"n": "50"}),
    (states.TOPIC_BLOCKED, {"topic": "Gesundheit"}),
)
# Signed in, never written to the assistant: the first use of the chat window.
FRESH = "dora"
# The line a delivery of `--deliver-on` puts into Anna's window.
LIVE_TEXT = "Erinnerung: Angebot nachfassen"
REFERENCE = contract_dir() / "shell" / "inputs"
# Concrete values for the placeholders of ui/pages.yaml; the room is created at start.
ROOM = "{room_id}"
_PLACEHOLDER = re.compile(r"\{[a-z][a-z0-9_]{0,39}\}")


class _Core:
    """assist-core as the chat window sees it: every event is taken."""

    async def deliver(self, event: dict[str, Any]) -> bool:
        del event
        return True


class _People:
    """The core's people lookup: Ben is found by his exact name."""

    async def people_lookup(self, person: str, query: str) -> list[dict[str, str]]:
        del person
        return [{"sub": "ben", "display_name": "Ben Berg"}] if query == "Ben Berg" else []


def _tool(name: str, title: str, **over: Any) -> dict[str, Any]:
    base = {
        "tool": name,
        "title": title,
        "description": f"{title} im Namen der Person.",
        "scope": "",
        "changed": False,
        "offerable": True,
        "reads_hint": True,
        "requests": [],
        "granted": [],
    }
    return {**base, **over}


class _Gate:
    """assist-gate for the tool servers and the workflows (synthetic values)."""

    async def tool_list(self, person: str) -> list[dict[str, Any]]:
        del person
        return [
            {
                "server": "wiki",
                "title": "Wiki",
                "data_class": "internal",
                "error": "",
                "tools": [
                    _tool("search_pages", "Seiten suchen", scope="all"),
                    _tool("edit_page", "Seite bearbeiten", reads_hint=False),
                    _tool("change_page", "Seite ändern", effect="write"),
                    _tool(
                        "read_history",
                        "Versionen lesen",
                        scope="persons",
                        requests=[{"person": "ben", "name": "Ben Berg"}],
                        granted=[{"person": "cem", "name": "Cem Çelik"}],
                    ),
                ],
            },
            {
                "server": "docs",
                "title": "Dokumente",
                "data_class": "internal",
                "error": "ASSIST-TOOLS-UNREACHABLE",
                "tools": [],
            },
        ]

    async def tool_mine(self, person: str) -> list[dict[str, Any]]:
        del person
        return [
            {
                "server": "wiki",
                "title": "Wiki",
                "off": False,
                "error": "",
                "tools": [
                    {
                        "tool": "search_pages",
                        "title": "Seiten suchen",
                        "description": "Sucht im Wiki.",
                        "state": "on",
                    }
                ],
            }
        ]

    async def flow_mine(self, person: str) -> list[dict[str, Any]]:
        del person
        return [{"title": "Urlaubsantrag", "examples": ["Ich möchte Urlaub beantragen"]}]

    async def flow_list(self, person: str) -> list[dict[str, Any]]:
        del person
        return [
            {
                "workflow": "urlaub",
                "title": "Urlaubsantrag",
                "released": True,
                "changed": False,
                "offerable": True,
            },
            {
                "workflow": "rechnung-pruefen",
                "title": "Rechnung prüfen",
                "released": False,
                "changed": False,
                "offerable": True,
            },
        ]

    async def delegation_grant(
        self,
        person: str,
        code: str,
        verifier: str,
        redirect_uri: str,
        *,
        purposes: list[str],
        max_days: int,
    ) -> dict[str, Any]:
        # The design check only looks at the grant page; nothing is granted here.
        del person, code, verifier, redirect_uri, purposes, max_days
        raise PermissionError("no grant in the design check")

    async def delegation_list(self, person: str) -> list[dict[str, Any]]:
        del person
        return []

    async def delegation_revoke(self, person: str, delegation_id: str, purpose: str) -> bool:
        del person, delegation_id, purpose
        return False


class _Verifier(StaticVerifier):
    """The stand-in sign-in; `refused` is signed in but holds no module role."""

    def __init__(self, tokens: dict[str, Caller], refused: str) -> None:
        super().__init__(tokens)
        self.refused = refused

    def verify(
        self, token: str, *, effect: str = "read", correlation_id: str | None = None
    ) -> Caller:
        if token == self.refused:
            raise AuthError("no module role", status=403)
        return super().verify(token, effect=effect, correlation_id=correlation_id)


@dataclass
class Served:
    app: FastAPI
    state: Installation
    token: str
    csrf: str
    # A token of a person without a module role (the state page "no access").
    refused: str = ""
    # The opaque ids of the sessions on the server the browser holds (ADR 0061).
    session: str = ""
    refused_session: str = ""
    fresh_session: str = ""


def _token(person: str) -> str:
    """A token shaped as the provider's, new for every run; the stand-in verifier decides."""

    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    claims = {"sub": person, "jti": secrets.token_urlsafe(16)}
    return f"{part({'alg': 'RS256'})}.{part(claims)}.{secrets.token_urlsafe(32)}"


def _no_provider(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(503)


def _catalog(config: Path) -> Path:
    """The reference system's catalog with its test branding and logo."""
    reference = json.loads((REFERENCE / "rs-anna-de-light.json").read_text(encoding="utf-8"))
    path = config / "services.json"
    path.write_text(json.dumps(reference["catalog"]), encoding="utf-8")
    shutil.copyfile(REFERENCE / "branding" / "logo.svg", config / "brand-logo")
    return path


def build(config: Path, port: int) -> Served:
    """assist-api with its stand-ins, reached at http://127.0.0.1:<port>."""
    if not 1024 <= port <= 65535:  # noqa: PLR2004
        raise ValueError("port must be between 1024 and 65535")
    config.mkdir(parents=True, exist_ok=True)
    catalog = _catalog(config)
    token, csrf = _token(PERSON), secrets.token_urlsafe(32)
    caller = Caller(PERSON, frozenset({"assist-member", "assist-admin"}), name="Anna Beispiel")
    gate = _Gate()
    rooms = GroupRooms(MemoryRoomStore())
    state = Installation(
        chat=MemoryWebChat(),
        core=_Core(),
        channel_secret=secrets.token_urlsafe(32),
        audit=AuditLog(emit=lambda row: None),
        platform=PlatformCatalog(catalog),
        rooms=rooms,
        room_memory=RoomMemory(rooms, MemoryRoomMemory()),
        room_reminders=RoomReminders(rooms, MemoryRoomReminders(rooms)),
        people=_People(),
        connections=StandInPersonRegistry(persons={token: PERSON}),
        workflow_gate=gate,
        tool_gate=gate,
        delegation=DelegationFlow(
            gate,
            issuer=f"http://{HOST}:{port}/realms/papaia",
            client_id="assist-gate",
            public_url=f"http://{HOST}:{port}",
            catalog=CatalogFile(catalog),
            audit=AuditLog(emit=lambda row: None),
        ),
    )
    refused = _token("sub-no-role")
    fresh = _token(FRESH)
    # The pages' sign-in with its session store; the provider is never asked, the
    # sessions of the run are started here, long enough for one browser run.
    signin = WebSignIn(
        issuer=f"http://{HOST}:{port}/realms/papaia",
        client_id="assist-api",
        client_auth=client_auth(),
        public_url=f"http://{HOST}:{port}",
        http=httpx.AsyncClient(transport=httpx.MockTransport(_no_provider)),
    )
    dora = Caller(FRESH, frozenset({"assist-member"}), name="Dora Beispiel")
    app = create_app(state, _Verifier({token: caller, fresh: dora}, refused), signin=signin)

    async def start(access: str) -> str:
        session_id, _ = await signin.sessions.start(
            TokenSet(access=access, expires_in=RUN_S), audit=state.audit, correlation_id="design"
        )
        return session_id

    session, refused_session = asyncio.run(start(token)), asyncio.run(start(refused))
    fresh_session = asyncio.run(start(fresh))
    return Served(app, state, token, csrf, refused, session, refused_session, fresh_session)


def cookies(served: Served) -> dict[str, str]:
    return {"assist_session": served.session, "assist_csrf": served.csrf}


async def seed(served: Served) -> dict[str, str]:
    """Create the room of the room page; the address of every page with a path."""
    transport = httpx.ASGITransport(app=served.app, client=(HOST, 40000))
    async with httpx.AsyncClient(
        transport=transport, base_url=f"http://{HOST}", cookies=cookies(served)
    ) as client:
        r = await client.post("/rooms", data={"csrf": served.csrf, "name": "Projekt Nord"})
        if r.status_code != 303:  # noqa: PLR2004
            raise RuntimeError(f"room not created: {r.status_code}")
        room = r.headers["location"].rsplit("/", 1)[1]
        r = await client.post(f"/rooms/{room}/members", data={"csrf": served.csrf, "q": "Ben Berg"})
        if r.status_code != 303:  # noqa: PLR2004
            raise RuntimeError(f"member not added: {r.status_code}")
        # One entry and one reminder of the room, so both lists are drawn.
        week = datetime.now(UTC).date() + timedelta(days=7)
        for path, data in (
            (f"/rooms/{room}/memory", {"text": "Abgabe der Unterlagen bis Freitag."}),
            (
                f"/rooms/{room}/reminders",
                {"text": "Protokoll schreiben", "date": week.isoformat(), "time": "09:00"},
            ),
        ):
            r = await client.post(path, data={"csrf": served.csrf, **data})
            if r.status_code != 303:  # noqa: PLR2004
                raise RuntimeError(f"{path} not written: {r.status_code}")
    # A short conversation, so the chat shows lines instead of its first state.
    await served.state.chat.add(PERSON, "person", "Was steht heute an?", secrets.token_hex(8))
    await served.state.chat.add(
        PERSON, "assistant", "Heute um 10:00 Uhr ist die Teamrunde.", secrets.token_hex(8)
    )
    # The six messages of F-ASS-06 cases 3 to 8 (ASS-46-A3), so the design check
    # and the browser journeys look at each of them in both themes and widths.
    for code, values in MESSAGES:
        body = states.line_body(code, "design-" + secrets.token_hex(4), values)
        await served.state.chat.add(PERSON, "error", body, secrets.token_hex(8))
    return addresses({ROOM: room})


def page_paths() -> list[str]:
    """The paths of ui/pages.yaml, in their order."""
    doc = yaml.safe_load((ROOT / "ui" / "pages.yaml").read_text(encoding="utf-8"))
    return [row["path"] for row in doc["pages"] if "path" in row]


def addresses(values: dict[str, str]) -> dict[str, str]:
    """Each path of ui/pages.yaml with its placeholders filled."""
    out: dict[str, str] = {}
    for path in page_paths():
        address = path
        for name in _PLACEHOLDER.findall(path):
            address = address.replace(name, values[name])
        out[path] = address
    return out


def storage_state(served: Served) -> dict[str, Any]:
    """Playwright's storage state with the session for the loopback address."""
    return {
        "cookies": [
            {
                "name": name,
                "value": value,
                "domain": HOST,
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": False,
                "sameSite": "Lax",
            }
            for name, value in cookies(served).items()
        ],
        "origins": [],
    }


def deliver_on(served: Served, trigger: Path, stop: threading.Event) -> None:
    """Each time `trigger` appears: one due reminder into Anna's window, then it goes."""
    n = 0
    while not stop.wait(0.1):
        if not trigger.exists():
            continue
        n += 1
        key = f"reminder:{'d' * 32}:{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}:{n}"
        asyncio.run(served.state.chat.add(PERSON, "assistant", LIVE_TEXT, key))
        trigger.unlink(missing_ok=True)


def _wait(base_url: str, seconds: float = 20) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            # Any answer means the server listens; without a session it is 401.
            httpx.get(base_url + "/", timeout=1)
            return
        except httpx.TransportError:
            pass
        time.sleep(0.2)
    raise RuntimeError("assist-api did not answer")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--storage-state", type=Path, required=True)
    parser.add_argument("--pages", type=Path, required=True)
    parser.add_argument(
        "--no-access-state",
        type=Path,
        help="also write the storage state of a person without a module role",
    )
    parser.add_argument(
        "--fresh-state", type=Path, help="also write the storage state of Dora (first use)"
    )
    parser.add_argument(
        "--deliver-on", type=Path, help="deliver a reminder to Anna whenever this file appears"
    )
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="assist-design-") as root:
        served = build(Path(root), args.port)
        pages = asyncio.run(seed(served))
        base_url = f"http://{HOST}:{args.port}"
        server = uvicorn.Server(
            uvicorn.Config(served.app, host=HOST, port=args.port, log_level="warning")
        )

        def ready() -> None:
            _wait(base_url)
            args.pages.write_text("\n".join(pages.values()) + "\n", encoding="utf-8")
            state = json.dumps(storage_state(served))
            args.storage_state.write_text(state, encoding="utf-8")
            if args.no_access_state is not None:
                refused = Served(
                    served.app,
                    served.state,
                    served.refused,
                    served.csrf,
                    session=served.refused_session,
                )
                no_access = json.dumps(storage_state(refused))
                args.no_access_state.write_text(no_access, encoding="utf-8")
            if args.fresh_state is not None:
                first = Served(
                    served.app, served.state, "", served.csrf, session=served.fresh_session
                )
                args.fresh_state.write_text(json.dumps(storage_state(first)), encoding="utf-8")
            print(f"design-serve: {base_url} ready, {PERSON} signed in", flush=True)

        threading.Thread(target=ready, daemon=True).start()
        stop = threading.Event()
        if args.deliver_on is not None:
            threading.Thread(
                target=deliver_on, args=(served, args.deliver_on, stop), daemon=True
            ).start()
        server.run()
        stop.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
