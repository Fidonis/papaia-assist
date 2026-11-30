"""The class of each model route from the platform catalog in a whole turn (ASS-36-A1).

The core runs the real planner and reader over a recording script model behind
the real model client, and reads the platform catalog with the kit's reader
from a file, as in the package. The catalog is the platform's golden catalog
(`tests/data/platform`); only the classes of the aliases are changed. What
the script model records is what reached a model.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from papaia_kit.audit import validate_event
from papaia_kit.catalog import ServicesReader

from app.auth.audit import AuditLog
from app.channels.codec import DirectRoom, decode_event, encode_event
from app.channels.contract import ChannelEvent
from app.core.content import DataClass
from app.core.planner import ModelPlanner, ModelReader
from app.core.platform_tools import PlatformTool, RoomContext, ToolError
from app.core.room_checks import Question
from app.errors import message
from app.models.client import ModelClient
from app.models.gateway import CHAT, STRUCTURED
from app.models.routes import ROUTE_CLASS_CODE, CatalogRoutes
from app.services.core_worker import AssistantConfig, Runtime

from .test_platform_tools_turn import SEARCH

ANNA, BOT, DM = "@anna:x", "@vera:x", "!dm"
FIXTURE = Path(__file__).parents[1] / "data" / "platform" / "core-gateway.services.json"
MARK = "D-v-7Q2X"
CEILING_NOTE = "Ein Teil der Inhalte ist für das eingesetzte Modell zu vertraulich"
NOTICE = message(ROUTE_CLASS_CODE, "de")
# Declared internal: the class of the answer decides (worst case of ASS-36-A1).
WIKI = SEARCH
# Declared confidential: the gate asks it only when the planner's route may see that.
VAULT = PlatformTool(
    server="vault",
    tool="contracts",
    description="Contracts of the company.",
    schema=SEARCH.schema,
    pin="sha256:p2",
    data_class=DataClass.CONFIDENTIAL,
)


def golden(**classes: object) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for m in document["models"]:
        if m["alias"] in classes:
            m["max_class"] = classes[m["alias"]]
    return document


def write(path: Path, document: dict[str, Any] | str) -> Path:
    """Replace the file by rename, as the core does."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(document if isinstance(document, str) else json.dumps(document), "utf-8")
    os.replace(tmp, path)
    return path


class ScriptModel:
    """Stand-in of the model gateway: answers per alias in order, records every request."""

    def __init__(self, chat: list[dict[str, Any]], structured: list[dict[str, Any]]) -> None:
        self.answers = {CHAT: list(chat), STRUCTURED: list(structured)}
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        queue = self.answers[body["model"]]
        answer = queue.pop(0) if queue else {"content": "Fertig."}
        return httpx.Response(200, json={"choices": [{"message": answer}]})

    def aliases(self) -> list[str]:
        return [r["model"] for r in self.requests]

    def saw(self, text: str) -> bool:
        return any(text in json.dumps(r, ensure_ascii=False) for r in self.requests)


def call(tool: PlatformTool) -> dict[str, Any]:
    fn = {"name": tool.name, "arguments": json.dumps({"query": "vertrag"})}
    return {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": fn}]}


def facts(text: str) -> dict[str, Any]:
    return {"content": json.dumps({"facts": [text], "steers_assistant": False})}


class Remote:
    """The person's tool servers: the answer carries the class it is given."""

    def __init__(self, data_class: str, *tools: PlatformTool) -> None:
        self.tools, self.data_class = list(tools), data_class
        self.calls: list[str] = []

    async def offered(self) -> list[PlatformTool]:
        return self.tools

    async def call(
        self,
        tool: PlatformTool,
        args: dict[str, Any],
        room: RoomContext | None = None,
        *,
        question: Question | None = None,
    ) -> dict[str, Any]:
        del room, question
        self.calls.append(tool.name)
        return {
            "text": f"Vertrag {MARK}: Laufzeit bis 2031.",
            "truncated": False,
            "data_class": self.data_class,
            "abstracted": True,
            "link": "https://wiki.example.test/vertraege/d-v",
        }

    async def prepare(self, tool: PlatformTool, args: dict[str, Any]) -> dict[str, Any]:
        raise ToolError("ASSIST-TOOLS-UNKNOWN")

    async def confirm(self, card: str) -> dict[str, Any]:
        raise ToolError("ASSIST-TOOLS-CARD")


class Workspace:
    async def mail_unread(self) -> list[Any]:
        return []

    async def calendar_today(self) -> list[Any]:
        return []

    async def mark_done(self, message_id: str) -> None: ...

    async def draft_reply(self, message_id: str, text: str) -> None: ...


class Stack:
    """assist-core of one person over a catalog file, a script model and her tool servers."""

    def __init__(
        self, catalog: Path, model: ScriptModel, remote: Remote, *, env: str = "confidential"
    ) -> None:
        self.routes = CatalogRoutes(
            ServicesReader(catalog), env=env, planner=CHAT, reader_alias=STRUCTURED
        )
        http = httpx.AsyncClient(base_url="http://litellm", transport=httpx.MockTransport(model))
        client = ModelClient(http, key="k", routes=self.routes.route)
        self.journal: list[tuple[str, dict[str, Any]]] = []
        self.audit_rows: list[dict[str, Any]] = []

        async def active(action: str) -> frozenset[str]:
            return frozenset()

        cfg = AssistantConfig(
            assistant="vera",
            name="Vera",
            principal=ANNA,
            own_id=BOT,
            roles={ANNA: frozenset({"staff"}), BOT: frozenset({"staff"})},
            tools=frozenset(),
            # The operator's class on the assistant's scale (`ceiling_from_env`).
            model_class={"confidential": DataClass.CONFIDENTIAL}.get(env, DataClass.INTERNAL),
            person="p-anna",
        )
        self.runtime = Runtime(
            cfg,
            ModelPlanner(client, model=CHAT),
            ModelReader(client, model=STRUCTURED),
            Workspace(),
            lambda k, f: self.journal.append((k, f)),
            stops=active,
            routes=self.routes,
            platform=remote,
            audit=AuditLog(writer="papaia-assist/assist-core", emit=self.audit_rows.append),
        )

    def ask(self, text: str = "Was steht im Vertrag D-v?") -> list[str]:
        e = ChannelEvent("matrix", DM, ANNA, ANNA, "message", "$1", text, direct=True)
        raw = encode_event(
            e, source="matrix://dev", members=(ANNA, BOT), dm=DirectRoom(DM, (ANNA, BOT))
        )
        result = asyncio.run(self.runtime.turn(*decode_event(raw)))
        return [o.text for o in result.outgoing if o.room == DM]


@pytest.mark.req("AR-12", "SE-14")
def test_ass_36_a1_catalog_internal_keeps_confidential_content_from_the_model(
    tmp_path: Path,
) -> None:
    # Catalog papaia-chat internal, operator confidential, room confidential.
    catalog = write(tmp_path / "services.json", golden(**{CHAT: "internal"}))
    model = ScriptModel([call(WIKI), {"content": "Dazu habe ich nichts."}], [facts("x")])
    remote = Remote("confidential", WIKI)
    stack = Stack(catalog, model, remote, env="confidential")
    [answer] = stack.ask()
    # The server answered with confidential content: no model saw the mark.
    assert remote.calls == [WIKI.name]
    assert model.requests and not model.saw(MARK)
    assert STRUCTURED not in model.aliases()
    # anna gets the fixed note with the link to the source.
    assert CEILING_NOTE in answer
    assert "Quelle: https://wiki.example.test/vertraege/d-v" in answer
    assert ("turn.item_withheld", {"reason": "model_class"}) in stack.journal
    assert stack.audit_rows == []


@pytest.mark.req("AR-12", "SE-14")
def test_ass_36_a1_internal_content_reaches_the_model(tmp_path: Path) -> None:
    catalog = write(tmp_path / "services.json", golden(**{CHAT: "internal"}))
    model = ScriptModel(
        [call(WIKI), {"content": "Die Laufzeit geht bis 2031."}], [facts(f"Vertrag {MARK}")]
    )
    stack = Stack(catalog, model, Remote("internal", WIKI), env="confidential")
    [answer] = stack.ask()
    assert model.aliases() == [CHAT, STRUCTURED, CHAT]
    assert model.saw(MARK)
    assert CEILING_NOTE not in answer


@pytest.mark.req("AR-12")
def test_a_server_declared_above_the_catalog_class_is_not_asked(tmp_path: Path) -> None:
    catalog = write(tmp_path / "services.json", golden(**{CHAT: "internal"}))
    model = ScriptModel([call(VAULT), {"content": "Dazu habe ich nichts."}], [])
    remote = Remote("confidential", VAULT)
    [answer] = Stack(catalog, model, remote, env="confidential").ask()
    assert remote.calls == [] and not model.saw(MARK)
    assert CEILING_NOTE in answer and "Quelle: vault" in answer


@pytest.mark.req("AR-12")
def test_two_aliases_with_different_catalog_classes_get_different_ceilings_in_one_turn(
    tmp_path: Path,
) -> None:
    # The planner's route may see confidential content, the reader's only internal.
    catalog = write(
        tmp_path / "services.json", golden(**{CHAT: "confidential", STRUCTURED: "internal"})
    )
    model = ScriptModel([call(WIKI), {"content": "Dazu habe ich nichts."}], [facts("x")])
    remote = Remote("confidential", WIKI)
    stack = Stack(catalog, model, remote, env="confidential")
    now = stack.routes.current()
    assert (now.planner.ceiling, now.reader.ceiling) == (DataClass.CONFIDENTIAL, DataClass.INTERNAL)
    [answer] = stack.ask()
    # The planner's route allowed the read; the reader's route kept the content out.
    assert remote.calls == [WIKI.name]
    assert model.aliases() == [CHAT, CHAT]
    assert not model.saw(MARK)
    assert CEILING_NOTE in answer
    # With the reader's route at confidential the same content is read.
    write(catalog, golden(**{CHAT: "confidential", STRUCTURED: "confidential"}))
    model.answers = {CHAT: [call(WIKI), {"content": "Bis 2031."}], STRUCTURED: [facts(MARK)]}
    model.requests.clear()
    stack.ask()
    assert model.aliases() == [CHAT, STRUCTURED, CHAT]
    assert MARK in json.dumps(model.requests[1])


def _refused(stack: Stack, model: ScriptModel, answer: list[str], alias: str, reason: str) -> None:
    # No model call at all, the fixed notice, one audit row without content.
    assert model.requests == []
    assert len(answer) == 1 and answer[0].endswith(NOTICE)
    assert any(k == "turn.model_route_closed" and alias in f["aliases"] for k, f in stack.journal)
    rows = [r for r in stack.audit_rows if r["object_ref"]["id"] == alias]
    assert len(rows) == 1
    [row] = rows
    assert row["result"] == "denied" and row["error_code"] == ROUTE_CLASS_CODE
    assert row["operation"] == "model_call" and row["sub"] == "p-anna"
    objects = row["detail"]["objects"]
    assert "env_class.confidential" in objects and "room_class.confidential" in objects
    assert f"reason.{reason}" in objects
    assert not any(MARK in json.dumps(r) or "Vertrag" in json.dumps(r) for r in stack.audit_rows)
    validate_event({**row, "time": "2026-11-25T10:00:00.000Z"})


def _without_class(document: dict[str, Any]) -> dict[str, Any]:
    del document["models"][0]["max_class"]
    return document


def _without_chat(document: dict[str, Any]) -> dict[str, Any]:
    document["models"] = [m for m in document["models"] if m["alias"] != CHAT]
    return document


def _without_models(document: dict[str, Any]) -> dict[str, Any]:
    del document["models"]
    return document


CASES: dict[str, tuple[Any, str]] = {
    "models-empty": (lambda d: {**d, "models": []}, "models_empty"),
    "models-missing": (_without_models, "catalog_invalid"),
    "class-missing": (_without_class, "catalog_invalid"),
    "class-bogus": (lambda d: golden(**{CHAT: "bogus"}), "catalog_invalid"),
    "class-empty": (lambda d: golden(**{CHAT: ""}), "catalog_invalid"),
    "class-wrong-case": (lambda d: golden(**{CHAT: "Confidential"}), "catalog_invalid"),
    "alias-missing": (_without_chat, "alias_missing"),
    "file-invalid": (lambda d: "{ not json", "catalog_invalid"),
}


@pytest.mark.req("AR-12")
@pytest.mark.parametrize("case", sorted(CASES))
def test_every_gap_in_the_catalog_refuses_the_model_call(tmp_path: Path, case: str) -> None:
    change, reason = CASES[case]
    catalog = write(tmp_path / "services.json", change(copy.deepcopy(golden())))
    model = ScriptModel([call(WIKI)], [facts("x")])
    stack = Stack(catalog, model, Remote("internal", WIKI), env="confidential")
    _refused(stack, model, stack.ask(), CHAT, reason)


@pytest.mark.req("AR-12")
def test_a_missing_catalog_file_refuses_the_model_call(tmp_path: Path) -> None:
    model = ScriptModel([call(WIKI)], [facts("x")])
    stack = Stack(tmp_path / "services.json", model, Remote("internal", WIKI))
    answer = stack.ask()
    _refused(stack, model, answer, CHAT, "catalog_absent")
    # Both aliases are closed: one row each, never the operator's class instead.
    assert sorted(r["object_ref"]["id"] for r in stack.audit_rows) == [CHAT, STRUCTURED]


@pytest.mark.req("AR-12")
def test_a_closed_reader_route_refuses_the_turn_too(tmp_path: Path) -> None:
    catalog = write(tmp_path / "services.json", golden(**{STRUCTURED: "bogus"}))
    # The kit rejects the file; with a catalog the kit accepts, the alias is missing.
    document = golden()
    document["models"] = [m for m in document["models"] if m["alias"] != STRUCTURED]
    write(catalog, document)
    model = ScriptModel([call(WIKI)], [facts("x")])
    stack = Stack(catalog, model, Remote("internal", WIKI))
    _refused(stack, model, stack.ask(), STRUCTURED, "alias_missing")


@pytest.mark.req("AR-12")
def test_a_class_lowered_between_two_turns_holds_in_the_second_without_a_restart(
    tmp_path: Path,
) -> None:
    catalog = write(tmp_path / "services.json", golden(**{STRUCTURED: "confidential"}))
    model = ScriptModel([call(WIKI), {"content": "Bis 2031."}], [facts(MARK)])
    remote = Remote("confidential", WIKI)
    stack = Stack(catalog, model, remote, env="confidential")
    stack.ask()
    assert model.saw(MARK)
    # The operator lowers papaia-chat in the catalog; the core is not restarted.
    write(catalog, golden(**{CHAT: "internal", STRUCTURED: "confidential"}))
    model.answers = {CHAT: [call(WIKI), {"content": "Nichts."}], STRUCTURED: [facts(MARK)]}
    model.requests.clear()
    [answer] = stack.ask("Und was steht noch im Vertrag D-v?")
    assert model.requests and not model.saw(MARK)
    assert CEILING_NOTE in answer
