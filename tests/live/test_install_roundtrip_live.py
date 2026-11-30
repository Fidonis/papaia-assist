"""Install, backup and restore round trip of the add-on (ASS-41-A1, A3, A4; OP-05, OP-06).

The steps an installation takes, in the order the platform takes them, against
the add-on's own database image (tests/live/roundtrip/compose.yml):

1. Install: an empty volume, the database starts, `assist-migrate` brings the
   schema to the newest step.
2. Data: memory entries, a reminder, a room and personal settings of a person.
3. Backup: the database stops and every volume the manifest marks
   `backup: include` is copied as a whole, as the platform's backup does.
4. After the backup the person deletes an entry; the erasure journal, which
   lies on the backup target, holds the line.
5. The host is removed with its volumes. A new, empty project gets the copy
   back, the database starts, `assist-migrate` runs twice and changes nothing,
   then `assist-erasure-replay restore` and `assist-post-restore` run; the
   latter reports both of its counts (`reminders_held`, `reminders_caught_up`).
6. Everything written before the backup is back, the deleted entry stays
   deleted, and each service role signs in with its password.

The service steps run from the checkout with the same entry point as the image
(`python -m app.services.main`). The project name, the port and every password
are made for one run and removed with it. `make test-roundtrip` runs this test;
CI runs it as the required job `roundtrip` of the live workflow.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml

from app.auth.audit import AuditLog
from app.core.group_rooms import Member, Room
from app.core.memory import PERSONAL, MemoryEntry
from app.db.migrate import ROLES, migrations
from app.db.reminders import DbReminders
from app.db.rooms import DbRoomStore
from app.db.shared import DbShared
from app.ops.erasure import MODULE, eraser_from_env

pytestmark = pytest.mark.roundtrip

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "tests" / "live" / "roundtrip" / "compose.yml"
ADDON = ROOT / "deploy" / "papaia-addon"
SERVICE = "assist-db"
NOW = datetime.now(UTC).replace(microsecond=0)
SETTINGS = {"language": "de", "notify": {"channel": "web"}}


def _included_volumes() -> list[str]:
    manifest = yaml.safe_load((ADDON / "papaia-app.yaml").read_text(encoding="utf-8"))
    return [v["name"] for v in manifest["volumes"] if v["backup"] == "include"]


def _addon_db_image() -> str:
    for line in (ADDON / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith("PAPAIA_ASSIST_POSTGRES_IMAGE="):
            return line.split("=", 1)[1].strip()
    raise AssertionError("PAPAIA_ASSIST_POSTGRES_IMAGE missing in .env.example")


class Host:
    """One compose project of the round trip; `down -v` removes it with its volumes."""

    def __init__(self, project: str, password: str) -> None:
        self.project = project
        self.image = _addon_db_image()
        self.env = {
            **os.environ,
            "ASSIST_ROUNDTRIP_DB_IMAGE": self.image,
            "ASSIST_ROUNDTRIP_DB_PASSWORD": password,
        }

    def compose(self, *args: str) -> str:
        r = subprocess.run(
            ["docker", "compose", "-p", self.project, "-f", str(COMPOSE), *args],
            capture_output=True,
            text=True,
            env=self.env,
            check=False,
            timeout=300,
        )
        assert r.returncode == 0, f"compose {args[0]}: {r.stderr[-2000:]}"
        return r.stdout

    def up(self) -> int:
        self.compose("up", "-d", "--wait", SERVICE)
        bound = self.compose("port", SERVICE, "5432").strip()
        return int(bound.rsplit(":", 1)[1])

    def volume(self, name: str) -> str:
        return f"{self.project}_{name}"

    def tar(self, name: str, *args: str, data: bytes | None = None) -> bytes:
        # The add-on's own image does the copy: no further image on the host.
        mode = ":ro" if data is None else ""
        r = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-i",
                "--name",
                f"{self.project}-copy-{secrets.token_hex(3)}",
                "--network",
                "none",
                "--entrypoint",
                "tar",
                "-v",
                f"{self.volume(name)}:/v{mode}",
                self.image,
                "-C",
                "/v",
                *args,
            ],  # fmt: skip
            input=data,
            capture_output=True,
            check=False,
            timeout=300,
        )
        assert r.returncode == 0, r.stderr.decode(errors="replace")[-2000:]
        return r.stdout


@pytest.fixture
def host() -> Iterator[Host]:
    project = (
        os.environ.get("ASSIST_ROUNDTRIP_PROJECT") or f"assist-roundtrip-{secrets.token_hex(4)}"
    )
    h = Host(project, secrets.token_urlsafe(24))
    try:
        yield h
    finally:
        h.compose("down", "-v", "--remove-orphans")


def _step(env: dict[str, str], *args: str) -> str:
    """One service step from the checkout, with the entry point of the image."""
    r = subprocess.run(
        [sys.executable, "-m", "app.services.main", *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        check=False,
        timeout=120,
    )
    assert r.returncode == 0, f"{args[0]}: {r.stderr[-2000:]}"
    return r.stdout


def _last_json(out: str) -> dict[str, Any]:
    line = [x for x in out.splitlines() if x.startswith("{")][-1]
    data = json.loads(line)
    assert isinstance(data, dict)
    return data


def _entry(content: str) -> MemoryEntry:
    at = int(NOW.timestamp())
    return MemoryEntry(
        owner="anna",
        content=content,
        kind="fact",
        origin_room="dm",
        origin_message="m",
        origin_at=at,
        label=PERSONAL,
        confirmed=True,
        derived=False,
        created_at=at,
        expires_at=at + 86400 * 30,
    )


class Installation:
    """The settings of one installation: passwords, journal folders, DSNs for a port."""

    def __init__(self, tmp: Path, owner_password: str) -> None:
        self.owner_password = owner_password
        self.passwords = {role: secrets.token_urlsafe(24) for role in ROLES}
        key = tmp / "erasure-hmac"
        key.write_text(secrets.token_hex(32) + "\n", encoding="ascii")
        key.chmod(0o600)
        # The journal lies on the backup target and outlives the host. The core
        # creates the module's file there and binds it into the writers (ADR 0048).
        target = tmp / "backup-target" / "erasure-journal"
        target.mkdir(parents=True)
        (target / f"{MODULE}.jsonl").touch(mode=0o600)
        (tmp / "papaia-erasure").mkdir()
        self.journal = {
            "ASSIST_ERASURE_TARGET_DIR": str(target),
            "ASSIST_ERASURE_LOCAL_DIR": str(tmp / "papaia-erasure"),
            "ASSIST_ERASURE_KEY_FILE": str(key),
        }
        self.local = tmp

    def dsn(self, port: int, role: str = "assist_owner") -> str:
        password = self.owner_password if role == "assist_owner" else self.passwords[role]
        return f"postgresql://{role}:{password}@127.0.0.1:{port}/assist"

    def step_env(self, port: int) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ASSIST_", "PAPAIA_"))}
        env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), env.get("PYTHONPATH", "")])
        env["ASSIST_DB_OWNER_DSN"] = self.dsn(port)
        for role, password in self.passwords.items():
            env[f"ASSIST_DB_PASSWORD_{role.upper()}"] = password
        return {**env, **self.journal}

    def new_local_copy(self, name: str) -> None:
        # The local copy of the journal was a volume of the old host: gone with it.
        local = self.local / name
        local.mkdir()
        self.journal["ASSIST_ERASURE_LOCAL_DIR"] = str(local)


def _migrate(inst: Installation, port: int) -> str:
    out = _step(inst.step_env(port), "assist-migrate")
    return [x for x in out.splitlines() if x.startswith("applied:")][-1]


async def _seed(inst: Installation, port: int) -> dict[str, Any]:
    core = DbShared(inst.dsn(port, "assist_core"), actor="assist-core")
    kept = await core.remember(_entry("Termine lieber vormittags"))
    erased = await core.remember(_entry("Projektname Seerose"))
    # The personal settings are written by assist-api.
    await DbShared(inst.dsn(port, "assist_api"), actor="assist-api").save_settings("anna", SETTINGS)
    api = DbReminders(inst.dsn(port, "assist_api"))
    reminder = await api.create(
        "anna", "Bericht abgeben", NOW + timedelta(days=2), "UTC", max_active=9
    )
    at = int(NOW.timestamp())
    room = Room(secrets.token_hex(16), "Vorstand", "anna", at, (Member("anna", "Anna", True, at),))
    await DbRoomStore(inst.dsn(port, "assist_api")).create(room)
    return {"kept": kept, "erased": erased, "reminder": reminder.id, "room": room.id}


async def _erase_after_backup(inst: Installation, port: int, entry_id: int) -> None:
    rows: list[dict[str, Any]] = []
    eraser = eraser_from_env(inst.journal, audit=AuditLog(emit=rows.append))
    assert eraser is not None
    # The order of the API: the journal line first, then the row.
    eraser.memory("anna", entry_id, reason="user_request")
    await DbShared(inst.dsn(port, "assist_core"), actor="assist-core").forget("anna", entry_id)
    assert rows, "the journal line writes its audit row"


async def _check(inst: Installation, port: int, seeded: dict[str, Any]) -> None:
    for role in ROLES:
        con = await asyncpg.connect(inst.dsn(port, role))
        await con.close()
    core = DbShared(inst.dsn(port, "assist_core"), actor="assist-core")
    memory = dict(await core.memory("anna"))
    assert seeded["kept"] in memory
    assert seeded["erased"] not in memory, "the deletion after the backup is replayed"
    web = DbShared(inst.dsn(port, "assist_api"), actor="assist-api")
    assert await web.settings("anna") == SETTINGS
    back = await DbReminders(inst.dsn(port, "assist_api")).get("anna", seeded["reminder"])
    assert back is not None
    assert back.text == "Bericht abgeben"
    assert back.state == "geplant"
    rooms = await DbRoomStore(inst.dsn(port, "assist_api")).rooms_of("anna")
    assert [r.id for r in rooms] == [seeded["room"]]


@pytest.mark.req("OP-05", "OP-06")
def test_install_backup_and_restore_on_an_empty_host(host: Host, tmp_path: Path) -> None:
    volumes = _included_volumes()
    assert volumes == ["assist-db-data"], "the round trip copies every included volume"
    inst = Installation(tmp_path, host.env["ASSIST_ROUNDTRIP_DB_PASSWORD"])
    newest = migrations()[-1][0]

    # 1 and 2: install with data.
    port = host.up()
    first = _migrate(inst, port)
    assert first.startswith("applied: [1, ") and first.endswith(f"]; schema: {newest}")
    seeded = asyncio.run(_seed(inst, port))

    # 3: backup with the database stopped, every included volume as a whole.
    host.compose("stop", SERVICE)
    backup = {name: host.tar(name, "--numeric-owner", "-cf", "-", ".") for name in volumes}
    assert all(len(b) > 1024 for b in backup.values())

    # 4: the person deletes an entry after the backup.
    port = host.up()
    asyncio.run(_erase_after_backup(inst, port, seeded["erased"]))

    # 5: the host goes with its volumes; an empty one gets the backup.
    host.compose("down", "-v", "--remove-orphans")
    inst.new_local_copy("papaia-erasure-new-host")
    host.compose("create", SERVICE)
    for name, data in backup.items():
        host.tar(name, "--numeric-owner", "-xpf", "-", data=data)
    port = host.up()
    assert _migrate(inst, port) == f"applied: []; schema: {newest}"
    assert _migrate(inst, port) == f"applied: []; schema: {newest}", "a second run changes nothing"
    replay = _last_json(_step(inst.step_env(port), "assist-erasure-replay", "restore"))
    assert replay["by_kind"] == {"erase": 1}
    assert replay["applied"] == 1
    # The seeded reminder is a time reminder due after the restore: no occasion
    # reminder to hold and no delivery job due before the restore to catch up.
    after = _last_json(_step(inst.step_env(port), "assist-post-restore"))
    assert after == {"reminders_held": 0, "reminders_caught_up": 0}

    # 6: everything from before the backup is back, the deletion holds.
    asyncio.run(_check(inst, port, seeded))
