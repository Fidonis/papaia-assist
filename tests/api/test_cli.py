"""Command line `assist` (FA-70, AR-15): every operation has a command, and only those."""

from __future__ import annotations

import json

import httpx
import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.operations import OPERATIONS
from app.api.state import Installation
from app.cli import build_parser, commands, run

TOKENS = {"t-admin": Caller("erik", frozenset({"assist-admin"}))}


@pytest.mark.req("FA-70", "AR-15")
def test_commands_match_the_operation_table() -> None:
    assert set(commands()) == {o.cli for o in OPERATIONS}


@pytest.mark.req("FA-70")
def test_command_calls_the_api(capsys: pytest.CaptureFixture[str]) -> None:
    state = Installation()
    transport = httpx.ASGITransport(app=create_app(state, StaticVerifier(TOKENS)))
    args = [
        "assistants",
        "create",
        "--data",
        '{"name": "Empfang", "principal": "function:empfang", "responsible": "dora"}',
    ]
    code = run(args, base_url="http://api", token="t-admin", transport=transport)
    assert code == 0
    assert json.loads(capsys.readouterr().out)["name"] == "Empfang"
    code = run(
        ["stops", "lift", "--scope", "assistant", "--value", "mira"],
        base_url="http://api",
        token="t-admin",
        transport=transport,
    )
    assert code == 1
    assert json.loads(capsys.readouterr().err)["code"] == "ASSIST-API-NOT-FOUND"


@pytest.mark.req("FA-70")
def test_parser_knows_path_parameters() -> None:
    ns = build_parser().parse_args(["assistants", "show", "--assistant-id", "a1"])
    assert ns.assistant_id == "a1"


@pytest.mark.req("FA-70", "FA-77")
def test_a_group_is_written_with_the_version_given_on_the_command_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    tokens = {"t-anna": Caller("anna", frozenset({"assist-member"}))}
    transport = httpx.ASGITransport(app=create_app(Installation(), StaticVerifier(tokens)))

    def call(args: list[str]) -> int:
        return run(args, base_url="http://api", token="t-anna", transport=transport)

    assert call(["personal", "show"]) == 0
    etag = json.loads(capsys.readouterr().out)["groups"]["memory"]["etag"]
    data = '{"learning_mode": "off"}'
    args = ["personal", "set", "--group", "memory", "--data", data]
    assert call(args) == 1
    assert json.loads(capsys.readouterr().err)["code"] == "ASSIST-SETTINGS-IF-MATCH"
    assert call([*args, "--if-match", etag]) == 0
    assert json.loads(capsys.readouterr().out)["values"] == {"learning_mode": "off"}
