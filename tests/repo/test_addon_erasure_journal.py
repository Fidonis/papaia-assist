"""The erasure journal in the add-on package (ADR 0048; PLT-66, ASS-19-A2, ASS-41-A4).

The core (from 1.10.0) creates the module's journal `papaia-assist.jsonl` at the
backup target, mode 0600 of the account that owns the configuration, and binds that
one file into the writer services alone: the services of the reserved actions
`erasure-replay` and `person-erase` and the service behind the personal-area entry.
The add-on's own compose file mounts nothing of the backup target; the core's
compatibility gate refuses it otherwise, even with `--force`. The writers run as the
account that owns the file and read the core's installation key `erasure-hmac`
directly; assist-core asks assist-api for the line of each of its deletions. A
restore of the platform runs `erasure-replay` and then `post-restore` on
assist-migrate before any service of the assistant starts (contract generation 14),
so no deleted entry comes back with a restore point.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
import yaml

from app.ops.erasure import MODULE

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "deploy" / "papaia-addon"
MANIFEST = PACKAGE / "papaia-app.yaml"
COMPOSE = PACKAGE / "docker-compose.yml"
HANDBOOK = ROOT / "docs" / "operations.md"

WRITERS = ("assist-api", "assist-migrate")
STEP = "assist-writer-init"
API_KEY_STEP = "assist-api-key-init"
LOCAL_VOLUME = "papaia-erasure"
API_KEY_VOLUME = "assist-api-client-key"
KEY_SOURCE = "${PAPAIA_CONFIG_DIR:?set by the core}/security/erasure-hmac"
# Where the core binds the module's file, inside an empty folder of the container
# (`CONTAINER_DIR` of the core's lib/erasure_journal.py).
TARGET_DIR = "/var/lib/papaia-backup/erasure-journal"
LOCAL_DIR = "/var/lib/papaia-assist/erasure"
KEY_FILE = "/run/papaia-assist/erasure-hmac"
CONFIG_OWNER = "${UID:-1000}:${GID:-1000}"
ERASURE_ENV = {
    "ASSIST_ERASURE_TARGET_DIR": TARGET_DIR,
    "ASSIST_ERASURE_LOCAL_DIR": LOCAL_DIR,
    "ASSIST_ERASURE_KEY_FILE": KEY_FILE,
}
WRITER_URL = "http${PAPAIA_PKI_DIR:+s}://assist-api:8080/channel"


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    return data


def _mounts(service: dict[str, Any]) -> list[dict[str, Any]]:
    """Every mount of a service in the long form: type, source, target, read_only."""
    result = []
    for mount in service.get("volumes", []):
        if isinstance(mount, dict):
            result.append(
                {
                    "type": mount["type"],
                    "source": mount["source"],
                    "target": mount["target"],
                    "read_only": bool(mount.get("read_only")),
                    "create": mount.get("bind", {}).get("create_host_path"),
                }
            )
            continue
        source, target, *mode = str(mount).split(":")
        if source.startswith("${"):
            # A short bind with a variable source holds a colon in the default.
            continue
        result.append(
            {
                "type": "bind" if source.startswith((".", "/")) else "volume",
                "source": source,
                "target": target,
                "read_only": mode == ["ro"],
                "create": None,
            }
        )
    return result


def _by_source(service: dict[str, Any], source: str) -> list[dict[str, Any]]:
    return [m for m in _mounts(service) if m["source"] == source]


def _short_source(volume: str) -> str:
    """The source of `src:dst[:mode]`; a `${VAR:-default}` in it may hold a colon."""
    depth = 0
    for index, char in enumerate(volume):
        if char == "{" and volume[index - 1 : index] == "$":
            depth += 1
        elif char == "}" and depth:
            depth -= 1
        elif char == ":" and not depth:
            return volume[:index]
    return volume


def _touches_target(source: str) -> bool:
    # The rule of the core's gate (lib/erasure_journal.compose_problems).
    return "PAPAIA_BACKUP_DIR" in source or "erasure-journal" in PurePosixPath(source).parts


def _writer_services(manifest: dict[str, Any]) -> set[str]:
    """The services the core binds the journal into (lib/erasure_journal.writer_services)."""
    found = {
        spec["service"]
        for name, spec in manifest.get("actions", {}).items()
        if name in ("erasure-replay", "person-erase")
    }
    found |= {e["address"]["service"] for e in manifest["exposes"] if e["kind"] == "me"}
    return found


@pytest.mark.req("FA-52", "OP-05")
def test_the_package_mounts_nothing_of_the_backup_target(compose: dict[str, Any]) -> None:
    found = []
    for name, service in compose["services"].items():
        for volume in service.get("volumes", []):
            source = volume.get("source") if isinstance(volume, dict) else _short_source(volume)
            if isinstance(source, str) and _touches_target(source):
                found.append(f"{name}: {source}")
    for name, volume in (compose.get("volumes") or {}).items():
        device = ((volume or {}).get("driver_opts") or {}).get("device")
        if isinstance(device, str) and _touches_target(device):
            found.append(f"volume {name}: {device}")
    assert found == []


@pytest.mark.req("FA-52", "OP-05")
def test_the_core_binds_the_journal_into_the_two_writers(manifest: dict[str, Any]) -> None:
    assert _writer_services(manifest) == set(WRITERS)
    # The core names the file after the add-on; the lines carry the same name.
    assert manifest["name"] == MODULE


@pytest.mark.req("FA-52", "OP-05")
@pytest.mark.parametrize("name", WRITERS)
def test_the_writers_run_as_the_owner_of_the_journal_file(
    compose: dict[str, Any], name: str
) -> None:
    service = compose["services"][name]
    # The core's file has mode 0600 and belongs to the account that owns the
    # configuration (UID and GID of the core's .env).
    assert service["user"] == CONFIG_OWNER, name
    env = service["environment"]
    for key, value in ERASURE_ENV.items():
        assert env.get(key) == value, (name, key)
    # A mirror needs a mount of its own; the package wires the target and the local copy.
    assert "ASSIST_ERASURE_MIRROR_DIR" not in env, name
    (local,) = _by_source(service, LOCAL_VOLUME)
    assert local["target"] == LOCAL_DIR and not local["read_only"], name
    (hmac_key,) = _by_source(service, KEY_SOURCE)
    assert hmac_key == {
        "type": "bind",
        "source": KEY_SOURCE,
        "target": KEY_FILE,
        "read_only": True,
        # Without the lifecycle profile there is no key: the service does not start.
        "create": False,
    }, name
    depends = service["depends_on"]
    assert depends[STEP] == {"condition": "service_completed_successfully"}, name


@pytest.mark.req("FA-52", "OP-05")
def test_no_other_service_knows_the_journal(compose: dict[str, Any]) -> None:
    for name, service in compose["services"].items():
        if name in WRITERS:
            continue
        env = service.get("environment", {})
        assert not [k for k in env if k in ERASURE_ENV], name
        assert _by_source(service, KEY_SOURCE) == [], name
    holders = {
        name for name, service in compose["services"].items() if _by_source(service, LOCAL_VOLUME)
    }
    assert holders == {*WRITERS, STEP}


@pytest.mark.req("FA-52", "SE-04")
def test_the_core_of_assist_asks_assist_api_for_its_lines(compose: dict[str, Any]) -> None:
    core = compose["services"]["assist-core"]
    assert core["user"] == "10001:10001"
    assert core["environment"]["ASSIST_ERASURE_WRITER_URL"] == WRITER_URL
    # The request is signed like the core's answers on the channel of assist-api.
    assert "ASSIST_INLET_SECRET" in core["environment"]
    assert core["environment"]["ASSIST_CHANNEL_URL"] == WRITER_URL
    assert set(core["networks"]) & set(compose["services"]["assist-api"]["networks"])
    assert not [m for m in _mounts(core) if m["source"] == LOCAL_VOLUME]
    assert STEP not in core.get("depends_on", {})
    others = [
        name
        for name, service in compose["services"].items()
        if "ASSIST_ERASURE_WRITER_URL" in service.get("environment", {})
    ]
    assert others == ["assist-core"]


@pytest.mark.req("FA-52", "SE-04")
def test_the_step_hands_the_writers_volumes_to_the_owner(compose: dict[str, Any]) -> None:
    step = compose["services"][STEP]
    # Root only to change owners; no network, no other capability, no other mount.
    assert step["user"] == "0:0"
    assert step["network_mode"] == "none"
    assert step["read_only"] is True
    assert step["cap_drop"] == ["ALL"]
    assert step["cap_add"] == ["CHOWN"]
    assert "no-new-privileges:true" in step["security_opt"]
    assert step["restart"] == "no"
    assert "environment" not in step
    assert step["entrypoint"] == ["/bin/sh", "-c"]
    mounts = _mounts(step)
    assert {(m["source"], m["target"], m["read_only"]) for m in mounts} == {
        (LOCAL_VOLUME, LOCAL_DIR, False),
        (API_KEY_VOLUME, "/client-keys/api", False),
    }
    (script,) = step["command"]
    assert script.endswith(f"chown {CONFIG_OWNER} {LOCAL_DIR} /client-keys/api")
    # The mode only while root still owns a fresh folder (no FOWNER), the local copy 0700.
    assert f"{LOCAL_DIR}:0700" in script
    assert re.search(r'stat -c %u "\$\$dir"\)" = 0 \]; then chmod', script)


@pytest.mark.req("SE-04", "OP-01")
def test_the_key_of_assist_api_is_made_as_its_account(compose: dict[str, Any]) -> None:
    services = compose["services"]
    step = services[API_KEY_STEP]
    assert step["command"] == ["assist-api-key"]
    assert step["user"] == services["assist-api"]["user"] == CONFIG_OWNER
    assert step["network_mode"] == "none"
    assert "cap_add" not in step
    assert step["environment"] == {"ASSIST_WEB_CLIENT_KEY_DIR": "/client-keys/api"}
    assert step["volumes"] == [f"{API_KEY_VOLUME}:/client-keys/api"]
    assert step["depends_on"] == {STEP: {"condition": "service_completed_successfully"}}
    # The gate's keys stay with uid 10001 and their own step.
    gate_step = services["assist-key-init"]
    assert gate_step["user"] == "10001:10001"
    assert "ASSIST_WEB_CLIENT_KEY_DIR" not in gate_step["environment"]
    assert services["assist-api"]["depends_on"][API_KEY_STEP] == {
        "condition": "service_completed_successfully"
    }


@pytest.mark.req("OP-05")
def test_the_local_copy_is_never_backed_up(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    assert LOCAL_VOLUME in compose["volumes"]
    assert "assist-erasure-key" not in compose["volumes"]
    top = {v["name"]: v for v in manifest["volumes"]}
    entry = {v["name"]: v for e in manifest["exposes"] for v in e.get("volumes", [])}
    assert top[LOCAL_VOLUME]["backup"] == "exclude"
    assert isinstance(top[LOCAL_VOLUME]["reason"], str) and top[LOCAL_VOLUME]["reason"]
    assert entry[LOCAL_VOLUME]["backup"] == "exclude"
    assert set(entry[LOCAL_VOLUME]["reason"]) == {"de", "en"}
    assert "assist-erasure-key" not in top and "assist-erasure-key" not in entry


@pytest.mark.req("OP-05")
def test_the_writers_certificates_belong_to_the_account_that_runs_the_core(
    manifest: dict[str, Any],
) -> None:
    # pki: without `uid` the files belong to the account that runs papaia-ctl, the
    # one the writers run as; the other services keep uid 10001.
    uids = {s["name"]: s.get("uid") for s in manifest["pki"]["services"]}
    assert {name: uids[name] for name in WRITERS} == dict.fromkeys(WRITERS)
    assert {
        n: u for n, u in uids.items() if n not in WRITERS and n != "assist-db"
    } == dict.fromkeys(("assist-core", "assist-gate", "assist-reader", "assist-timer"), 10001)


@pytest.mark.req("FA-52", "OP-05")
def test_restore_runs_replay_and_post_restore_on_the_migrate_step(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    actions = manifest["actions"]
    assert actions["erasure-replay"]["service"] == "assist-migrate"
    assert actions["erasure-replay"]["args"] == ["assist-erasure-replay"]
    assert actions["post-restore"]["service"] == "assist-migrate"
    assert actions["post-restore"]["args"] == ["assist-post-restore"]
    for name in ("erasure-replay", "post-restore"):
        assert actions[name]["description"], name
        assert not actions[name].get("destructive", False), name
    # Only the reserved actions: nothing else for `addon run`.
    assert set(actions) == {"erasure-replay", "post-restore"}
    migrate = compose["services"]["assist-migrate"]
    # The image runs `python -m app.services.main`; the action's arguments replace
    # the command, and the trigger comes from PAPAIA_ERASURE_TRIGGER (ASSIST-050).
    assert migrate["command"] == ["assist-migrate"]
    assert "entrypoint" not in migrate
    assert "ASSIST_DB_OWNER_DSN" in migrate["environment"]


@pytest.mark.req("OP-05")
def test_the_manifest_requires_generation_14(manifest: dict[str, Any]) -> None:
    # Generations are additive: a later one named alone includes 14.
    assert max(manifest["requires"]["addon_api"]) >= 14  # noqa: PLR2004


@pytest.mark.req("OP-05")
def test_the_handbook_names_the_platform_run_actions() -> None:
    text = HANDBOOK.read_text(encoding="utf-8")
    section = text.split("### Löschjournal einspielen", 1)[1].split("\n## ", 1)[0]
    # The platform runs both actions; the manual commands stay as a fallback.
    assert "erasure-replay" in section and "post-restore" in section
    assert "papaia-ctl restore" in section
    fallback = section.split("Rückfallweg", 1)
    assert len(fallback) == 2  # noqa: PLR2004
    assert "docker compose" in fallback[1]
    assert "run --rm assist-migrate assist-erasure-replay restore" in fallback[1]
    assert "run --rm assist-migrate assist-post-restore" in fallback[1]


@pytest.mark.req("OP-05")
def test_the_handbook_shows_where_the_restore_actions_report() -> None:
    text = HANDBOOK.read_text(encoding="utf-8")
    restore = text.split("## Wiederherstellung", 1)[1].split("\n## ", 1)[0]
    # The platform's runs are `compose run --rm` containers, gone after the run: the
    # logs of the regular migrate container do not show them.
    checks = restore.split("Rückfallweg", 1)[0]
    # Named once, as the place that does not show these runs.
    assert checks.count("papaia-addon-assist-migrate-1") == 1
    assert "papaia-addon-assist-migrate-1` zeigt also nicht" in checks
    for where in (
        "erasure_replayed",
        "post_restore_applied",
        "module_action_run",
        "erasure_probe",
        "backup.log",
        "audit/papaia-ctl.jsonl",
    ):
        assert where in checks, where


@pytest.mark.req("OP-05")
def test_the_handbook_names_catch_up_and_release_after_a_restore() -> None:
    # ASS-19-A3, A4: the operator learns how reminders behave after a restore.
    text = HANDBOOK.read_text(encoding="utf-8")
    section = text.split("### Verhalten von Erinnerungen", 1)[1].split("\n## ", 1)[0]
    assert "höchstens einmal" in section
    assert "„Nachgeholt nach einer Wiederherstellung" in section
    assert "„angehalten“" in section
    assert "/delegation" in section
    assert "kein Dienstkonto" in section
