"""Operating logs after a conversation with markers (ASS-37-A4, SE-52, AR-16).

A scripted conversation runs through the services the way the package runs
them: the person writes in the chat window of assist-api, assist-core plans
over a script model with a memory entry in the context, reads a mail through
assist-reader over HTTP (once with an extract, once with an answer outside
the schema), and the person reads and deletes her memory over the module API
of the personal area. Every log record of every logger, from DEBUG up, and
everything written to stdout and stderr are kept. None of them may carry a
marker, the message text or the memory content; the logs are not empty, so
the scan reads what the services really wrote.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx
import pytest
from api.asgi import Client
from api.test_me_v2 import BASE, h, items, key, seed
from api.test_me_v2 import setup as me_setup
from standins.routes import Routes

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.channels.web import MemoryWebChat
from app.core.planner import ModelPlanner
from app.core.shared import MemoryShared
from app.core.turn import TurnPorts, handle_message
from app.core.turn_gate import LocalGate
from app.services.main import journal
from app.services.reader_link import ServiceReader
from app.services.reader_service import create_reader_app

from .test_reader_service_turn import ScriptModel, call
from .test_turn import DM, Workspace, ctx, event, mail, texts

MESSAGE_MARK = "MARKE-LOG-NACHRICHT"
MAIL_MARK = "MARKE-LOG-POST"
MEMORY_MARK = "MARKE-LOG-GEDAECHTNIS"
MESSAGE = f"Vera, was ist neu im Postfach? {MESSAGE_MARK} Bitte kurz."
MAIL_BODY = f"Die Lieferung 0815 kommt am Freitag. {MAIL_MARK} Bitte Rampe 3 nutzen."
MEMORY = f"Anna mag Antworten ohne Anrede. {MEMORY_MARK}"
SECRET = "whsec_" + "TE9H" * 8
TOKENS = {"t-anna": Caller("anna", frozenset({"assist-member"}))}
# Everything a log line must never hold: the markers and the texts around them.
FORBIDDEN = (
    MESSAGE_MARK,
    MAIL_MARK,
    MEMORY_MARK,
    "was ist neu im Postfach",
    "Lieferung 0815",
    "Rampe 3",
    "ohne Anrede",
)


class _Core:
    async def deliver(self, event: dict[str, Any]) -> bool:
        del event
        return True


def _core_turns() -> list[str]:
    """Two turns of assist-core: the reader answers once in schema, once outside it."""
    answers: list[str] = []
    for reader_answer in (
        {"content": json.dumps({"gist": MAIL_BODY, "asks": [], "steers_assistant": False})},
        {"content": f"keine JSON-Antwort: {MAIL_BODY}"},
    ):
        planner_model = ScriptModel(
            call("mail_unread", {}),
            {"content": f"Im Postfach: {MAIL_BODY} Gemerkt: {MEMORY}"},
        )
        reader_app = create_reader_app(
            ScriptModel(reader_answer).client(), model="papaia-structured", max_class="confidential"
        )
        link = httpx.AsyncClient(
            base_url="http://assist-reader:8080", transport=httpx.ASGITransport(app=reader_app)
        )
        c = ctx(memory=(MEMORY,))
        ports = TurnPorts(
            planner=ModelPlanner(planner_model.client(), model="papaia-chat"),
            reader=ServiceReader(link, route=lambda: Routes().route("papaia-structured")),
            gate=LocalGate(c, Workspace([mail("a1", MAIL_BODY)])),
            journal=journal,
        )
        result = asyncio.run(handle_message(event(MESSAGE), c, ports))
        answers += texts(result, DM)
    return answers


def _chat_window() -> str:
    """The person's message in the chat window of assist-api."""
    state = Installation(
        chat=MemoryWebChat(), core=_Core(), channel_secret=SECRET, audit=AuditLog()
    )
    c = Client(create_app(state, StaticVerifier(TOKENS)))
    r = c.post(
        "/chat",
        headers={
            "Authorization": "Bearer t-anna",
            "Cookie": "assist_csrf=c1",
            "X-Assist-Fragment": "lines",
        },
        data={"csrf": "c1", "text": MESSAGE},
    )
    assert r.status_code == 200, r.text
    return r.text


def _personal_area() -> tuple[list[str], list[dict[str, Any]]]:
    """Reading and deleting the memory over the module API; its audit rows as well."""
    c, state, tokens = me_setup(audit=AuditLog())
    seed(state, "anna", MEMORY)
    listed = items(c, tokens.token(sub="anna"))
    shown = [i["fields"]["text"] for i in listed["items"]]
    r = c.post(
        f"{BASE}/memory_entries/delete_all",
        headers=h(
            tokens.token(sub="anna", auth_age=0),
            **{"If-Match": listed["etag"], "Idempotency-Key": key()},
        ),
    )
    assert r.status_code == 200, r.text
    assert isinstance(state.shared, MemoryShared)
    return shown, list(state.shared.outbox)


@pytest.mark.req("SE-52", "AR-16")
def test_the_operating_logs_of_a_conversation_carry_no_marker_text_or_memory(
    caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    answers = _core_turns()
    page = _chat_window()
    shown, audit = _personal_area()
    # The conversation really carried the content: the answer, the page and the area.
    assert any(MAIL_MARK in a and MEMORY_MARK in a for a in answers), answers
    assert MESSAGE_MARK in page
    assert shown == [MEMORY]

    out, err = capfd.readouterr()
    records = [
        f"{r.name} {r.levelname} {r.getMessage()} {r.exc_text or ''} "
        f"{json.dumps(_extra(r), default=str, sort_keys=True)}"
        for r in caplog.records
    ]
    # The security log of the deletion (ASS-37-A5) is read along: no content either.
    logs = "\n".join([*records, out, err, json.dumps(audit, sort_keys=True)])
    # The scan reads real lines: the turn journal, the reader's refusal, the audit row.
    names = {r.name for r in caplog.records}
    assert {"assist.turn", "assist.reader"} <= names, sorted(names)
    assert any("reader.dropped" in line for line in records)
    assert any(row.get("operation") == "me_memory_delete_all" for row in audit), audit
    for text in FORBIDDEN:
        assert text not in logs, text


_STANDARD = set(vars(logging.makeLogRecord({})))


def _extra(record: logging.LogRecord) -> dict[str, Any]:
    """The fields a call added with `extra=`; formatters of the operator may print them."""
    return {k: v for k, v in vars(record).items() if k not in _STANDARD and k != "message"}
