"""Guarantee set in M1: restore holds the module (OP-05) and nothing calls out (OP-12, OP-07).

Module level only; the acceptance through papaia-ctl restore points and on an
isolated installation is due in M6.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from api.asgi import Client

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation
from app.core.governance import Chain
from app.core.memory import LearningMode, Statement, learn
from app.core.memory_store import MemoryStore
from app.core.restore import RestoreError, RestoreHold
from app.core.stops import StopRegistry, StopTarget


def _store() -> MemoryStore:
    s = MemoryStore()
    for text in ("Ich mag Termine lieber vormittags.", "Bitte keine Emojis."):
        e = learn(
            Statement(text, "principal", "dm:anna", "m", 0), owner="anna", mode=LearningMode.ASK
        ).entry
        assert e is not None
        s.add(e)
    return s


@pytest.mark.req("OP-05")
@pytest.mark.sector("E-23")
def test_restore_holds_every_effect_until_the_logs_are_applied() -> None:
    stops = StopRegistry(Chain())
    original = _store()
    backup = original.snapshot()
    original.delete("anna", original.view("anna")[0][0])

    hold = RestoreHold(stops)
    hold.begin()
    target = StopTarget("zulip", "mira", "mail.draft")
    assert stops.active_for(target) == {"installation"}
    with pytest.raises(RestoreError):
        hold.finish(by="person:erik")  # logs not yet applied
    restored = MemoryStore.restore(backup, deletion_log=original.deletion_log)
    hold.logs_applied(deletion_log=len(original.deletion_log))
    with pytest.raises(RestoreError):
        hold.finish(by="system:restore")  # only a person lifts the hold
    hold.finish(by="person:erik")
    assert stops.active_for(target) == frozenset()
    assert len(restored.view("anna")) == 1
    assert [e.kind for e in stops.chain.entries] == [
        "stop.set",
        "restore.logs_applied",
        "stop.lifted",
    ]


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    attempts: list[Any] = []
    real = socket.socket.connect

    def guarded(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = host == "localhost"
        if not local:
            attempts.append(address)
            raise OSError("outbound connection blocked by test")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    yield attempts


@pytest.mark.req("OP-12", "OP-07")
def test_api_serves_without_any_outbound_connection(no_network: list[Any]) -> None:
    tokens = {"t": Caller("erik", frozenset({"assist-admin", "assist-member"}))}
    c = Client(create_app(Installation(), StaticVerifier(tokens)))
    h = {"Authorization": "Bearer t", "Idempotency-Key": "k"}
    assert (
        c.post(
            "/api/v1/assistants",
            headers=h,
            json={"name": "Empfang", "principal": "function:empfang", "responsible": "dora"},
        ).status_code
        == 201
    )
    assert c.get("/api/v1/assistants", headers=h).status_code == 200
    assert c.get("/settings", headers={"Authorization": "Bearer t"}).status_code == 200
    assert no_network == []


@pytest.mark.req("OP-07")
def test_no_code_sends_data_to_a_vendor() -> None:
    src = Path(__file__).resolve().parents[2] / "src" / "app"
    hosts = set()
    for f in src.rglob("*.py"):
        hosts |= set(re.findall(r"https?://([\w.-]+)", f.read_text()))
    # schemas.openid.net names the back-channel logout event; it is an
    # identifier of the specification and never contacted. `prefs` is the
    # preference store of the platform on its internal network (ADR 0053).
    allowed = {"localhost", "json-schema.org", "schemas.openid.net", "km", "llm", "api", "prefs"}
    assert hosts <= allowed, hosts
