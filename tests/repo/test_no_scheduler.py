"""One named due service, no other scheduler (ASS-14-A4, F-ASS-14; ADR 0041 replaces FA-61).

Timed work of the assistant runs in exactly one module, `timer/main.py`, the
entry point of the container `assist-timer`. Every other module of the product
code stays free of schedulers, timer calls and loops that sleep.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "app"
# The one module allowed to wait for due times (ASS-14-A4).
ALLOWED = frozenset({"timer/main.py"})
FORBIDDEN_MODULES = {
    "sched",
    "apscheduler",
    "schedule",
    "crontab",
    "celery",
    "rq",
    "huey",
    "aiocron",
    "croniter",
}
FORBIDDEN_CALLS = {"call_later", "call_at"}


def _violations(tree: ast.AST) -> list[str]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names if a.name.split(".")[0] in FORBIDDEN_MODULES]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in FORBIDDEN_MODULES:
                out.append(node.module)
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_CALLS:
            out.append(node.attr)
        elif isinstance(node, ast.While):
            # a loop that sleeps is a scheduler of its own
            sleeps = [
                n for n in ast.walk(node) if isinstance(n, ast.Attribute) and n.attr == "sleep"
            ]
            if sleeps:
                out.append(f"sleep loop at line {node.lineno}")
    return out


def _found(sources: dict[str, str]) -> dict[str, list[str]]:
    found = {}
    for name, text in sources.items():
        v = _violations(ast.parse(text))
        if v and name not in ALLOWED:
            found[name] = v
    return found


def _product_code() -> dict[str, str]:
    return {
        path.relative_to(SRC).as_posix(): path.read_text(encoding="utf-8")
        for path in SRC.rglob("*.py")
    }


@pytest.mark.req("FA-61")
def test_no_scheduler_in_the_product_code_but_the_due_service() -> None:
    assert _found(_product_code()) == {}


@pytest.mark.req("FA-61")
def test_the_allowed_module_is_the_due_service_and_it_waits() -> None:
    code = _product_code()
    assert set(ALLOWED) <= set(code)
    # The list names a module that really is the timer, not a stale entry.
    assert any("sleep loop" in v for v in _violations(ast.parse(code["timer/main.py"])))


@pytest.mark.req("FA-61")
def test_the_check_finds_a_planted_scheduler() -> None:
    planted = "import sched\nimport time\nwhile True:\n    time.sleep(60)\n"
    assert len(_violations(ast.parse(planted))) == 2  # noqa: PLR2004


@pytest.mark.req("FA-61")
def test_a_second_timer_planted_next_to_the_allowed_one_fails_the_check() -> None:
    planted = "import time\nwhile True:\n    time.sleep(15)\n"
    code = {**_product_code(), "core/second_timer.py": planted}
    assert set(_found(code)) == {"core/second_timer.py"}


@pytest.mark.req("FA-61")
def test_the_image_marks_itself_as_the_product_so_the_test_clock_stops_the_start() -> None:
    dockerfile = (ROOT / "docker" / "assist" / "Dockerfile").read_text(encoding="utf-8")
    assert "ASSIST_BUILD=release" in dockerfile


@pytest.mark.req("FA-61")
def test_an_adr_records_that_the_due_service_replaces_the_schedule_provider() -> None:
    adr = ROOT / "docs" / "adr" / "0041-ein-faelligkeitsdienst-ohne-token.md"
    text = adr.read_text(encoding="utf-8")
    assert "FA-61" in text
    assert "timer/main.py" in text
