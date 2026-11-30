"""The platform halt through the kit's `HaltGuard` (PLT-61, OPS-20, KE-15; sicherheit 4.11).

The assistant keeps no reader of its own: every service gets the kit guard for
the read-only state folder in `PAPAIA_HALT_DIR`, and the kit's `halt`
conformance suite runs against the assistant's checks (scripts/halt_driver.py).
A last test enumerates every place that asks the stop check before an effect,
so no call site loses the check unnoticed.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import halt_driver
import pytest
from papaia_kit import contract_dir
from papaia_kit.conformance import run_halt_suite
from papaia_kit.halt import HaltGuard

from app.core import halt
from app.core.halt import SCOPE, watch_from_env

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "app"
# The kit's command line, installed next to the interpreter.
CLI = str(Path(sys.executable).parent / "papaia-kit")


def _steps() -> list[str]:
    data = json.loads((contract_dir() / "vectors" / "halt.json").read_text(encoding="utf-8"))
    return [step["name"] for step in data["steps"]]


@pytest.mark.req("FA-73", "NF-06")
def test_every_service_gets_the_kit_guard_for_the_state_folder(tmp_path: Path) -> None:
    guard = watch_from_env({"PAPAIA_HALT_DIR": str(tmp_path)})
    assert isinstance(guard, HaltGuard) and guard.enabled
    assert guard.halted() is False
    # Without the folder the assistant runs stand-alone: no guard to ask.
    assert watch_from_env({}) is None
    assert watch_from_env({"PAPAIA_HALT_DIR": ""}) is None
    # The module's former variable is not read any more (one name for every module).
    assert watch_from_env({"ASSIST_HALT_DIR": str(tmp_path)}) is None
    assert SCOPE == "platform"


@pytest.mark.req("FA-73", "NF-06")
def test_in_the_suite_a_missing_folder_is_a_start_error() -> None:
    with pytest.raises(ValueError, match="PAPAIA_HALT_DIR"):
        watch_from_env({"PAPAIA_MODE": "suite"})


@pytest.mark.req("FA-73", "NF-06")
def test_a_relative_folder_is_refused() -> None:
    with pytest.raises(ValueError, match="absolute"):
        watch_from_env({"PAPAIA_HALT_DIR": "state"})


@pytest.mark.req("FA-73", "NF-06")
def test_the_module_keeps_no_copy_of_the_reader() -> None:
    """Only the kit opens and parses `halt.json`; the module merely names the guard."""
    tree = ast.parse((SRC / "core" / "halt.py").read_text(encoding="utf-8"))
    imported = {
        node.module if isinstance(node, ast.ImportFrom) else alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    assert imported <= {"__future__", "collections.abc", "papaia_kit.halt"}
    assert not hasattr(halt, "HaltWatch") and not hasattr(halt, "parse")
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        # Docstrings may name the file; no code of the module opens it.
        docs = {
            id(node.value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        }
        literals = [
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
        ]
        assert not any("halt.json" in value for value in literals), path
        if path != SRC / "core" / "halt.py":
            assert "papaia_kit.halt" not in text, path


@pytest.mark.req("FA-73", "NF-06")
def test_the_kit_conformance_case_passes_for_the_assistant(tmp_path: Path) -> None:
    result = run_halt_suite(halt_driver.AssistHaltDriver, workdir=tmp_path)
    assert result.ok, [(c.name, c.failures) for c in result.cases if not c.ok]
    assert [c.name for c in result.cases] == _steps()


@pytest.mark.req("FA-73", "NF-06")
def test_the_driver_command_passes_over_the_line_protocol(tmp_path: Path) -> None:
    """What `make check-halt` runs: the kit's command line with the driver command."""
    driver = f"{sys.executable} {ROOT / 'scripts' / 'halt_driver.py'}"
    junit = tmp_path / "conformance-halt.xml"
    done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
        [CLI, "conformance", "halt", "--driver", driver, "--junit", str(junit)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"{len(_steps())} checks, 0 failed" in done.stdout
    assert 'failures="0"' in junit.read_text(encoding="utf-8")


# -- guarded call sites ----------------------------------------------------------------------

# Where the platform halt enters a service: the reader is built once per
# process and handed to the stop check (assist-core, assist-gate) or to the
# installation (assist-api).
HALT_ENTRIES = {
    ("services/main.py", "_worker"),
    ("services/main.py", "_gate_stopped"),
    ("services/main.py", "stop_settings"),
}

# Every call of a stop check that carries the halt, with what it guards
# (kit action). Removing one fails this list; a new one must be added here.
GUARDED = {
    # assist-core: the conversation step
    ("services/core_worker.py", "Runtime.turn", "self.stops"): "model",
    ("services/core_worker.py", "Runtime.silenced", "self.stops"): "send",
    ("core/turn_gate.py", "LocalGate.step", "self.ctx.stop_check"): "write",
    ("core/turn_gate.py", "LocalGate._remote_read", "stop"): "model",
    ("core/turn_gate.py", "LocalGate._remote_write", "stop"): "write",
    ("core/app_draft.py", "_allowed", "ctx.stop_check"): "write",
    ("core/workflow_lane.py", "_decide", "ctx.stop_check"): "step",
    # assist-core and assist-api: deliveries of reminders and occasions
    ("core/reminders.py", "deliver", "stopped"): "delivery",
    ("core/room_reminders.py", "deliver_room", "stopped"): "delivery",
    ("core/occasions.py", "check", "stopped"): "delivery",
    # assist-gate: exchanges, tool and flow calls
    ("services/main.py", "_gate_stopped.stopped", "held"): "send",
    ("services/gate_flow.py", "FlowLink._halted", "self.stopped"): "step",
    ("services/gate_tools.py", "ToolLink._halted", "self.stopped"): "write",
    ("services/gate_tools.py", "ToolLink._stop", "self.stopped"): "write",
    ("services/gate_tools.py", "ToolLink.draft", "self._stop"): "write",
    # assist-api: acceptance of messages and notices, deliveries
    ("routers/ui_chat.py", "_stopped", "state.held"): "send",
    ("routers/ui_rooms.py", "register.deliver", "state.held"): "send",
    ("routers/api_due.py", "register.stopped", "state.held"): "delivery",
    ("routers/api_flow_notice.py", "register.stopped", "state.held"): "delivery",
    ("routers/api_flow_notice.py", "register.take", "stopped"): "delivery",
    ("routers/api_studio_notice.py", "register.stopped", "state.held"): "delivery",
    ("routers/api_studio_notice.py", "register.take", "stopped"): "delivery",
    # assist-api: the test message of My area for the chat window (MF-12)
    ("routers/api_channel_test.py", "register.held", "state.held"): "delivery",
    ("routers/api_channel_test.py", "register.test", "held"): "delivery",
}

_CHECKS = {
    "self.stops",
    "self.ctx.stop_check",
    "ctx.stop_check",
    "stop",
    "stopped",
    "held",
    "self.stopped",
    "self._stop",
    "state.held",
}


def _calls(names: set[str]) -> set[tuple[str, str, str]]:
    """(file, enclosing function, callee) of every call whose callee is in `names`."""
    found: set[tuple[str, str, str]] = set()
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))

        def visit(node: ast.AST, scope: tuple[str, ...], rel: str = rel) -> None:
            for child in ast.iter_child_nodes(node):
                inner = scope
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                    inner = (*scope, child.name)
                elif isinstance(child, ast.Call) and ast.unparse(child.func) in names:
                    found.add((rel, ".".join(scope), ast.unparse(child.func)))
                visit(child, inner)

        visit(tree, ())
    return found


@pytest.mark.req("FA-73", "NF-06")
def test_the_halt_enters_every_service_through_the_kit_guard() -> None:
    entries = {(f, scope) for f, scope, _ in _calls({"watch_from_env"})}
    assert entries == HALT_ENTRIES
    main = (SRC / "services" / "main.py").read_text(encoding="utf-8")
    assert "from app.core.halt import watch_from_env" in main


@pytest.mark.req("FA-73", "NF-06")
def test_every_guarded_call_site_is_listed() -> None:
    assert _calls(_CHECKS) == set(GUARDED)
    assert set(GUARDED.values()) == {"write", "send", "model", "step", "delivery"}
