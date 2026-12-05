"""The operations handbook `docs/operations.md` (ASS-41-A5; spec F-ASS-37).

Installation, update, backup, restore, emergency stop and key change are
described, and every name the handbook gives an operator exists in the
package: settings, volumes, services and the commands of the core.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
HANDBOOK = ROOT / "docs" / "operations.md"
PACKAGE = ROOT / "deploy" / "papaia-addon"

SECTIONS = (
    "Installation",
    "Update",
    "Sicherung",
    "Wiederherstellung",
    "Not-Aus",
    "Schlüsseltausch",
)
# Commands of the core the handbook may name (core README, contract generations 13, 14).
CORE_COMMANDS = {
    "addon install",
    "addon start",
    "addon stop",
    "addon check",
    "addon upgrade",
    "addon rollback",
    "backup",
    "restore",
    "upgrade",
    "rollback",
    "doctor",
    "start",
    "halt",
    "realm sync",
    # Registers the public keys of the module's clients (core 1.10.0, client_keys).
    "realm keys",
    # Issues the audit client certificate of the source papaia-assist (core 1.10.0,
    # docs/audit.md), until the core issues it at install and start (ADR 0051).
    "audit cert",
}


@pytest.fixture(scope="module")
def text() -> str:
    return HANDBOOK.read_text(encoding="utf-8")


@pytest.mark.req("OP-05", "OP-06")
def test_every_task_has_its_section(text: str) -> None:
    headings = re.findall(r"^## (.+)$", text, flags=re.MULTILINE)
    for section in SECTIONS:
        assert any(h.startswith(section) for h in headings), section


@pytest.mark.req("OP-05")
def test_settings_named_exist_in_the_package(text: str) -> None:
    env = (PACKAGE / ".env.example").read_text(encoding="utf-8")
    keys = set(re.findall(r"^([A-Z][A-Z0-9_]+)=", env, flags=re.MULTILINE))
    named = set(re.findall(r"`(PAPAIA_ASSIST_[A-Z0-9_]+)", text))
    assert named
    assert named <= keys, sorted(named - keys)


@pytest.mark.req("OP-05")
def test_volumes_and_services_named_exist_in_the_package(text: str) -> None:
    compose = yaml.safe_load((PACKAGE / "docker-compose.yml").read_text(encoding="utf-8"))
    known = set(compose["volumes"]) | set(compose["services"])
    named = set(re.findall(r"`(assist-[a-z-]+)`", text))
    assert {"assist-db-data", "assist-delegation-key", "assist-migrate"} <= named
    assert named <= known, sorted(named - known)


@pytest.mark.req("OP-01")
def test_only_commands_of_the_core_are_named(text: str) -> None:
    second = "install|start|stop|check|upgrade|rollback|sync|keys|cert"
    used = set(re.findall(rf"papaia-ctl ([a-z]+(?: (?:{second}))?)", text))
    assert used
    assert used <= CORE_COMMANDS, sorted(used - CORE_COMMANDS)


# The core runs every add-on as `docker compose -p <basename of the add-on path>`
# (core 1.10.0, tools/lib/sh/addon.sh `_addon_compose`); the handbook installs
# from `<Checkout>/deploy/papaia-addon`, and `-p` wins over the file's `name:`.
PROJECT = PACKAGE.name


def _compose() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(
        (PACKAGE / "docker-compose.yml").read_text(encoding="utf-8")
    )
    return loaded


@pytest.mark.req("OP-05")
def test_the_handbook_names_the_project_the_core_uses(text: str) -> None:
    assert "deploy/papaia-addon" in text
    assert f"Compose-Projekt `{PROJECT}`" in text
    assert f"`{PROJECT}-<Dienst>-1`" in text
    assert f"`{PROJECT}_<Volume>`" in text


@pytest.mark.req("OP-05")
def test_container_and_volume_names_follow_the_core_project(text: str) -> None:
    compose = _compose()
    commands = re.findall(r"docker (?:logs|exec -it|volume rm) ([^\s`]+)", text)
    assert commands
    containers = {f"{PROJECT}-{service}-1" for service in compose["services"]}
    volumes = {f"{PROJECT}_{volume}" for volume in compose["volumes"]}
    for name in commands:
        assert name in containers | volumes, name
    assert f"{PROJECT}-assist-migrate-1" in commands
    assert f"{PROJECT}-assist-db-1" in commands
    assert f"{PROJECT}_assist-delegation-key" in commands


@pytest.mark.req("OP-06")
def test_key_change_removes_the_containers_before_the_volume(text: str) -> None:
    section = text.split("### Versiegelungsschlüssel der Vollmachten", 1)[1]
    stop = section.index("papaia-ctl addon stop papaia-assist --clean-up")
    remove = section.index(f"docker volume rm {PROJECT}_assist-delegation-key")
    assert stop < remove
