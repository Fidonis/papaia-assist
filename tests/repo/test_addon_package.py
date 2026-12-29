"""The add-on package `deploy/papaia-addon/` (ASS-39, PLT-31; spec F-ASS-35).

One installation serves every person: the package wires the services into the core,
offers the assistant to the catalog and the personal area, and publishes nothing past
the core's proxy. These checks need no running stack; the install in a test stack is
part of the joint acceptance runs.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from papaia_kit.conformance.manifest import check_manifest_files

from app.api import delegation_flow, me_reminders, me_v2, registry_grant_flow, signin
from app.core import personal_settings as ps
from app.core.reminders import STATE_LINE as STATES
from app.ops.network import check_network
from app.pki import SERVICES as PKI_SERVICES

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "deploy" / "papaia-addon"
MANIFEST = PACKAGE / "papaia-app.yaml"
COMPOSE = PACKAGE / "docker-compose.yml"
ENV_EXAMPLE = PACKAGE / ".env.example"
DOCKERFILE = ROOT / "docker" / "assist" / "Dockerfile"

# The services of the assistant (spec F-ASS-01). The reader sits on the isolated
# network of contract generation 16 (ASS-35, tests/repo/test_reader_isolation.py).
SERVICES = {
    "assist-api",
    "assist-core",
    "assist-gate",
    "assist-reader",
    "assist-timer",
    "assist-db",
}
ONE_SHOT = {
    "assist-migrate",
    "assist-key-init",
    "assist-api-key-init",
    "assist-key-publish",
    "assist-writer-init",
    "assist-audit-init",
}
# The private key of each client lies in a volume of its own (ASS-39-A1): the key step
# writes it, the client reads it, the publish step reads only the public set next to it.
CLIENT_KEYS = {"assist-api": "assist-api-client-key", "assist-gate": "assist-gate-client-key"}
KEY_ENV = {"assist-api": "ASSIST_WEB_CLIENT_KEY_FILE", "assist-gate": "ASSIST_GATE_CLIENT_KEY_FILE"}
# Runs as root to write into the core's folder, but without any capability: it cannot
# read a file of another account with mode 0600, so it never sees a private key. The
# other root steps keep the capabilities below.
ROOT_STEPS = {"assist-db", "assist-key-publish", "assist-writer-init", "assist-audit-init"}
# The writers of the erasure journal and the step that makes the key of assist-api run
# as the account that owns the core's configuration, which owns the journal file the
# core binds (ADR 0048).
CONFIG_OWNER = "${UID:-1000}:${GID:-1000}"
OWNER_SERVICES = {"assist-api", "assist-migrate", "assist-api-key-init"}
# Capabilities a step keeps (ADR 0048): the writer step hands the writers' volumes to
# the account that owns the configuration; the audit step reads the core's audit key of
# papaia-assist, which belongs to root or to that account, and hands its copy to the
# account of assist-api (ADR 0051); nothing else adds a capability but the database.
CAPABILITIES = {
    "assist-db": ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"],
    "assist-writer-init": ["CHOWN"],
    "assist-audit-init": ["CHOWN", "DAC_OVERRIDE"],
}
# The core's audit client folder of the source papaia-assist (ADR 0051).
AUDIT_CLIENTS = "${PAPAIA_CONFIG_DIR:?set by the core}/infra/audit/clients/papaia-assist"
AUDIT_COPY = "assist-api-audit-client"
# Core services the package attaches, and nothing else (least privilege): the proxy
# reaches the pages, the identity provider signs in and exchanges, the model gateway
# answers, the audit service takes events, the mail relay sends, the preference
# store of My area tells how a person wants to be notified, and My area (me-web)
# calls the module API of the personal area at assist-api.
ATTACH = {
    "nginx-proxy-manager",
    "keycloak",
    "litellm",
    "papaia-audit",
    "smtp-relay",
    "prefs",
    "me-web",
}
# Variables the core writes into the add-on's environment or its own `.env`; UID and
# GID name the account that owns the configuration (root `.env` of the core).
FROM_CORE = {
    "UID",
    "GID",
    "PAPAIA_PROJECT",
    "PAPAIA_PKI_DIR",
    "PAPAIA_MODEL_KEY",
    "PAPAIA_SECURITY_PROFILE",
    "PAPAIA_CONFIG_DIR",
    "PAPAIA_BACKUP_DIR",
}
PERSON_VARIABLES = ("ASSIST_PRINCIPAL", "ASSIST_PERSON", "ASSIST_LINKED", "ASSIST_MEMBER_PERSONS")
SECRET_KEY = re.compile(r"(PASSWORD|SECRET|_KEY)$")
BACKUP = {
    "assist-api-audit-client": "exclude",
    "assist-api-client-key": "exclude",
    "assist-db-data": "include",
    "assist-delegation-key": "exclude",
    "assist-gate-client-key": "exclude",
    "papaia-erasure": "exclude",
}


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path
    return data


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    return _yaml(MANIFEST)


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    return _yaml(COMPOSE)


def _entries(manifest: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [e for e in manifest["exposes"] if e["kind"] == kind]


def _env_example() -> dict[str, str]:
    pairs = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            pairs[key.strip()] = value.strip()
    return pairs


@pytest.mark.req("OP-01")
def test_manifest_passes_the_manifest_suite_of_the_kit() -> None:
    result = check_manifest_files([MANIFEST], compose=COMPOSE)
    assert result.ok, [(c.name, c.failures) for c in result.failed]


@pytest.mark.req("OP-01")
def test_manifest_names_the_module_and_contract_generation(manifest: dict[str, Any]) -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert manifest["name"] == "papaia-assist"
    # The release the package belongs to; the project carries it with a development suffix.
    version = re.sub(r"\.dev\d+$", "", project["version"])
    assert manifest["version"] == version
    (primary,) = [c for c in manifest["components"] if c["role"] == "primary"]
    assert primary["version"] == version
    assert f"PAPAIA_ASSIST_IMAGE=ghcr.io/fidonis/papaia-assist:{version}" in ENV_EXAMPLE.read_text(
        encoding="utf-8"
    )
    # Generation 13: the backup reads the volume declaration (BE-14); 14: the restore runs
    # the reserved actions erasure-replay and post-restore (ADR 0048); 16: the isolated
    # network of the reader (ADR 0064); 17: assist-gate joins the network Flow offers
    # for modules (ADR 0065); 20: the core issues the audit client certificate of the
    # add-on before `up`; 32: core 1.16.0, the first to make the key folder of a
    # declared service account before `up`. Generations are additive, and a core
    # below 32 must refuse the manifest, so 32 alone is named. Flow is an optional
    # neighbour: the core starts and upgrades the assistant after it, never requires it.
    assert manifest["requires"] == {
        "addon_api": [32],
        "addons": [{"name": "papaia-flow", "optional": True}],
    }
    for entry in manifest["exposes"]:
        assert entry.get("requires", {"addon_api": [12]}) == {"addon_api": [12]}, entry["id"]


@pytest.mark.req("OP-01")
def test_no_service_publishes_a_port(compose: dict[str, Any]) -> None:
    # ASS-39-A4: nothing of the assistant is reachable past the core's proxy.
    for name, service in compose["services"].items():
        assert "ports" not in service, name
        assert service.get("network_mode") in (None, "none"), name
        assert "extra_hosts" not in service, name


@pytest.mark.req("OP-02")
def test_every_network_is_internal_and_there_is_no_way_out(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    networks = compose["networks"]
    assert networks, "the package declares its networks"
    for name, network in networks.items():
        assert network.get("internal") is True, name
        assert not network.get("external"), name
    assert "egress" not in manifest["networks"]


@pytest.mark.req("OP-02")
def test_the_network_rule_of_the_module_passes_on_the_package(compose: dict[str, Any]) -> None:
    # The rule of `assist doctor --network`: the reader shares each network with
    # LiteLLM alone or with assist-core alone; every other service stays internal.
    assert check_network(compose) == []


@pytest.mark.req("SE-04")
def test_the_key_volume_is_mounted_where_the_image_makes_a_directory_for_its_user(
    compose: dict[str, Any],
) -> None:
    # A fresh named volume takes owner and mode of the image's directory; without one
    # Docker makes it root:root 0755 and the step cannot write the key.
    services = compose["services"]
    targets = {
        name: str(m).split(":")[1]
        for name in ("assist-key-init", "assist-gate")
        for m in services[name]["volumes"]
        if str(m).startswith("assist-delegation-key:")
    }
    assert set(targets) == {"assist-key-init", "assist-gate"}
    (target,) = set(targets.values())
    assert services["assist-key-init"]["environment"]["ASSIST_GRANT_KEY_DIR"] == target
    assert services["assist-gate"]["environment"]["ASSIST_GRANT_KEY_DIR"] == target
    assert str(services["assist-gate"]["volumes"][0]).endswith(":ro")
    steps = " ".join(
        line.strip().rstrip("\\")
        for line in DOCKERFILE.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    made = re.search(rf"mkdir -p {re.escape(target)}( |$)", steps)
    owned = re.search(rf"chown 10001:10001 {re.escape(target)}( |$)", steps)
    private = re.search(rf"chmod 0?700 {re.escape(target)}( |$)", steps)
    assert made and owned and private, steps


@pytest.mark.req("OP-01")
def test_the_core_attaches_only_the_services_the_assistant_calls(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    app_network = manifest["networks"]["app_network"]
    assert app_network == "${PAPAIA_PROJECT:-papaia}-papaia-assist-net"
    assert set(manifest["networks"]["attach"]) == ATTACH
    # The compose file creates the bridge the core's override attaches to.
    named = [n for n in compose["networks"].values() if n.get("name") == app_network]
    assert len(named) == 1


@pytest.mark.req("OP-01")
def test_services_are_the_ones_of_the_assistant_and_hardened(compose: dict[str, Any]) -> None:
    services = compose["services"]
    assert set(services) == SERVICES | ONE_SHOT
    for name, service in services.items():
        assert service.get("read_only") is True, name
        assert service.get("cap_drop") == ["ALL"], name
        assert "no-new-privileges:true" in service.get("security_opt", []), name
        assert service.get("labels", {}).get("de.fidonis.module") == "papaia-assist", name
        assert "privileged" not in service, name
        if name in OWNER_SERVICES:
            assert service.get("user") == CONFIG_OWNER, name
        elif name not in ROOT_STEPS:
            assert service.get("user") == "10001:10001", name
        assert sorted(service.get("cap_add", [])) == CAPABILITIES.get(name, []), name


@pytest.mark.req("OP-01")
def test_database_sits_only_on_its_own_network(compose: dict[str, Any]) -> None:
    services = compose["services"]
    db_networks = set(services["assist-db"]["networks"])
    assert db_networks == {"assist-db"}
    users = {n for n, s in services.items() if "assist-db" in s.get("networks", [])}
    assert users == {
        "assist-db",
        "assist-migrate",
        "assist-api",
        "assist-core",
        "assist-gate",
        "assist-timer",
    }


# What the due service must never hold (ASS-14-A5): a model key, a client secret,
# a secret of the gate or of the conversation inlet.
TIMER_FORBIDDEN = re.compile(r"LITELLM|MODEL_KEY|CLIENT_SECRET|GATE_|INLET_|OIDC")


@pytest.mark.req("OP-02", "FA-61")
def test_the_due_service_reaches_only_its_database_and_assist_api(compose: dict[str, Any]) -> None:
    # ASS-14-A5: no network to the model gateway or to tool servers.
    services = compose["services"]
    timer = services["assist-timer"]
    # The network name of the specification (F-ASS-14, A-02).
    assert set(timer["networks"]) == {"assist-db", "assist-timer-net"}
    members = {n for n, s in services.items() if "assist-timer-net" in s.get("networks", [])}
    assert members == {"assist-timer", "assist-api"}
    assert compose["networks"]["assist-timer-net"] == {"internal": True}
    assert "assist-timer" not in compose["networks"]
    assert timer["command"] == ["assist-timer"]
    env = timer["environment"]
    assert env["ASSIST_DB_DSN"].startswith("postgresql://assist_timer:")
    assert [k for k in env if TIMER_FORBIDDEN.search(k)] == []
    assert not TIMER_FORBIDDEN.search(" ".join(str(v) for v in env.values()))
    assert "volumes" not in timer or all("/pki/" in str(m) for m in timer["volumes"])
    # assist-api checks the events with the same secret, the core never sees it.
    assert services["assist-api"]["environment"]["ASSIST_DUE_SECRET"] == env["ASSIST_DUE_SECRET"]
    assert "ASSIST_DUE_SECRET" not in services["assist-core"]["environment"]
    assert "ASSIST_DUE_SECRET" not in services["assist-gate"]["environment"]


@pytest.mark.req("OP-01")
def test_images_are_pinned(compose: dict[str, Any]) -> None:
    images = {n: s["image"] for n, s in compose["services"].items()}
    assert re.search(r"@sha256:[0-9a-f]{64}\}$", images["assist-db"])
    for name, image in images.items():
        if name != "assist-db":
            assert image.startswith("${PAPAIA_ASSIST_IMAGE:-"), name


@pytest.mark.req("OP-01")
def test_catalog_offers_the_assistant_with_its_page(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # PLT-31-A1, ASS-39-A2: the manager's module list and the switcher read this entry.
    # ASS-39-A3: page, roles and route come with the bundle only, so an installation
    # without it has no entry of the assistant (with a core checkout:
    # tests/repo/test_install_without_assistant.py).
    (workspace,) = _entries(manifest, "ui")
    roles = {r["name"] for r in workspace["roles"]}
    assert roles == {"assist-member", "assist-admin"}
    (page,) = workspace["ui"]
    assert page["host_key"] == "assistant"
    assert page["path"] == "/"
    assert set(page["visible_for_roles"]) == roles
    ingress = manifest["integration"]["nginx"]
    assert ingress == [
        {
            "host_key": "assistant",
            "service": "assist-api",
            "port": 8080,
            "websocket": False,
            "max_body": "10m",
        }
    ]
    assert "assist-api" in compose["services"]
    networks = compose["services"]["assist-api"]["networks"]
    assert "assist-front" in networks


@pytest.mark.req("OP-01")
def test_personal_area_finds_the_assistant(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    (me,) = _entries(manifest, "me")
    assert me["audience"] == "assist-api"
    assert me["identity"] == ["person"]
    assert me["address"]["service"] in compose["services"]
    # Contract version 2: address, base path and audience come from this entry only.
    assert me["address"]["path"] == me_v2.BASE
    area = manifest["personal_settings"]
    assert area["api"] == me_v2.CONTRACT
    assert area["module"] == "papaia-assist" == me_v2.MODULE
    assert area["exposes"] == me["id"]
    assert "endpoint" not in area
    assert {c["id"] for c in area["data"]["categories"]} == set(me_v2.CATEGORIES)
    for category in area["data"]["categories"]:
        assert category["erasure"] == me_v2.CATEGORIES[category["id"]].erasure
        if category["erasure"] == "self":
            path = f"{me_v2.BASE}/data/{category['id']}/erase"
            assert category["erasure_endpoint"] == path


@pytest.mark.req("OP-01")
def test_my_area_reaches_the_module_api_on_the_add_on_network(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # The core renders the address of `assist.me` as http://assist-api:8080 and me-web
    # calls it directly; me-web resolves and reaches it only when the core attaches it
    # to the add-on network, which assist-api is on.
    (me,) = _entries(manifest, "me")
    assert "me-web" in manifest["networks"]["attach"]
    service = compose["services"][me["address"]["service"]]
    front = [
        key
        for key, net in compose["networks"].items()
        if net.get("name") == manifest["networks"]["app_network"]
    ]
    assert front and front[0] in service["networks"]
    assert me["address"]["port"] == 8080


@pytest.mark.req("OP-01")
def test_personal_settings_declare_what_assist_api_serves(manifest: dict[str, Any]) -> None:
    groups = {g["id"]: g for g in manifest["personal_settings"]["groups"]}
    assert set(groups) == {*ps.GROUPS, me_v2.COLLECTION, me_reminders.GROUP}
    fields = [f["key"] for f in groups[me_v2.COLLECTION]["item"]["fields"]]
    assert fields == [*me_v2.EDITABLE, *me_v2.READ_ONLY]
    reminders = groups[me_reminders.GROUP]["item"]["fields"]
    assert [f["key"] for f in reminders] == [*me_reminders.EDITABLE, *me_reminders.READ_ONLY]
    states = next(f for f in reminders if f["key"] == "status")["options"]
    assert {o["value"] for o in states} == set(STATES)
    for gid, group in ps.GROUPS.items():
        declared = groups[gid]
        assert tuple(s["key"] for s in declared["settings"]) == group.keys, gid
        assert declared["sensitive"] is group.sensitive, gid
    levels = [o["value"] for o in groups["approvals"]["settings"][1]["options"]]
    assert levels == [0, 1, 2, 3, 4, 5]
    for setting in groups["approvals"]["settings"]:
        if setting["key"] in ps.LEVEL_KEYS:
            assert [o["value"] for o in setting["options"]] == levels, setting["key"]
            assert "default" not in setting, setting["key"]


@pytest.mark.req("OP-01")
def test_delegation_is_held_by_the_gate_only(manifest: dict[str, Any]) -> None:
    held = [e for e in manifest["exposes"] if "delegation" in e]
    assert len(held) == 1
    purposes = held[0]["delegation"]["purposes"]
    assert purposes == ["assist.event", "assist.tools", "assist.room-check"]
    volumes = {v["name"]: v["backup"] for e in manifest["exposes"] for v in e.get("volumes", [])}
    # The sealing key and the client keys never go into a backup (ISB-P05).
    assert volumes == BACKUP


@pytest.mark.req("OP-01")
def test_pki_requests_match_the_services(manifest: dict[str, Any], compose: dict[str, Any]) -> None:
    # ASS-39-A5: under kritis every internal link uses a certificate of the platform PKI.
    requested = {s["name"] for s in manifest["pki"]["services"]}
    assert requested == {*PKI_SERVICES, "assist-db"}
    assert requested <= set(compose["services"])
    for name in requested:
        mounts = compose["services"][name]["volumes"]
        assert any(f"/papaia-assist/{name}:" in str(m) for m in mounts), name


@pytest.mark.req("OP-01")
def test_every_variable_is_documented_and_secrets_are_placeholders(compose: dict[str, Any]) -> None:
    example = _env_example()
    used = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", COMPOSE.read_text(encoding="utf-8")))
    assert used - FROM_CORE <= set(example), sorted(used - FROM_CORE - set(example))
    for key, value in example.items():
        if SECRET_KEY.search(key) and key != "PAPAIA_MODEL_KEY":
            assert value.startswith(("GENERATE_", "CHANGE_ME")), key
    assert example["PAPAIA_MODEL_KEY"] == ""


@pytest.mark.req("OP-01")
def test_no_person_is_configured_by_variable() -> None:
    # One installation for every person: no person in docker/ or the package. The
    # core takes the person of each turn from the signed event (ASS-01).
    files = [p for p in (ROOT / "docker").rglob("*") if p.is_file()]
    files += [p for p in PACKAGE.rglob("*") if p.is_file()]
    hits = [
        (p.relative_to(ROOT).as_posix(), name)
        for p in files
        for name in PERSON_VARIABLES
        if re.search(rf"\b{name}\b", p.read_text(encoding="utf-8", errors="replace"))
    ]
    assert hits == []


@pytest.mark.req("OP-05")
def test_the_backup_declaration_is_the_one_the_core_reads(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # ASS-41-A4: `papaia-ctl backup` reads the top-level `volumes[]` (generation 13); every
    # volume of the package is named, the sealing key never goes into a backup.
    declared = manifest["volumes"]
    assert [v["name"] for v in declared] == sorted(compose["volumes"])
    for volume in declared:
        assert set(volume) <= {"name", "backup", "reason"}, volume
        assert volume["backup"] in ("include", "exclude"), volume
        reason = volume.get("reason")
        assert isinstance(reason, str) and 0 < len(reason) <= 200, volume  # noqa: PLR2004
    backup = {v["name"]: v["backup"] for v in declared}
    assert backup == BACKUP
    # The same choice as the entry of the personal area the kit checks.
    entry = {v["name"]: v["backup"] for e in manifest["exposes"] for v in e.get("volumes", [])}
    assert entry == backup


@pytest.mark.req("OP-01")
def test_install_and_upgrade_come_after_flow_without_needing_it(
    manifest: dict[str, Any],
) -> None:
    # ASS-41-A1: the assistant installs on a core without Flow; with Flow, the core's
    # dependency order starts and upgrades it after Flow. Me is a profile of the core
    # and always comes first.
    (flow,) = manifest["requires"]["addons"]
    assert flow == {"name": "papaia-flow", "optional": True}


@pytest.mark.req("OP-01")
def test_both_clients_declare_their_public_key_for_the_core(manifest: dict[str, Any]) -> None:
    # The core's realm sync registers these files with private_key_jwt (papaia
    # architecture "Client keys"); no realm token and no console step is needed.
    assert manifest["client_keys"] == [
        {"client": "assist-api", "jwks_file": "keys/assist-api.jwks.json"},
        {"client": "assist-gate", "jwks_file": "keys/assist-gate.jwks.json"},
    ]


@pytest.mark.req("OP-01")
def test_both_clients_declare_their_sign_in_addresses_for_the_core(
    manifest: dict[str, Any],
) -> None:
    # The core's realm sync sets exactly these paths on the host of the host key
    # `assistant` (contract generation 18). A client without them has no redirect
    # URI, and the identity provider refuses the sign-in. The paths are the ones
    # the code sends.
    assert manifest["client_addresses"] == [
        {
            "client": "assist-api",
            "host_key": "assistant",
            "redirects": ["/signin/callback"],
            "post_logout": ["/"],
            "backchannel_logout": signin.BACKCHANNEL_PATH,
        },
        {
            "client": "assist-gate",
            "host_key": "assistant",
            "redirects": [delegation_flow.CALLBACK, registry_grant_flow.CALLBACK],
        },
    ]
    assert "/signin/callback" in signin.PATHS
    hosts = {entry["host_key"] for entry in manifest["integration"]["nginx"]}
    assert {entry["host_key"] for entry in manifest["client_addresses"]} <= hosts


@pytest.mark.req("OP-01")
def test_no_secret_of_the_two_clients_remains(manifest: dict[str, Any]) -> None:
    secret = re.compile(r"ASSIST_(WEB|GATE)_CLIENT_SECRET")
    files = [MANIFEST, COMPOSE, ENV_EXAMPLE, PACKAGE / "README.md", ROOT / ".env.example"]
    hits = [p.name for p in files if secret.search(p.read_text(encoding="utf-8"))]
    assert hits == []
    assert not [k for k in manifest["env_prompts"] if secret.search(k)]


@pytest.mark.req("OP-01")
def test_install_needs_no_step_at_the_identity_providers_console(
    manifest: dict[str, Any],
) -> None:
    console = re.compile(r"console|credentials tab", re.IGNORECASE)
    notes = " ".join(manifest["install_notes"])
    assert not console.search(notes)
    install = (PACKAGE / "README.md").read_text(encoding="utf-8").split("## Install", 1)[1]
    install = install.split("\n## ", 1)[0]
    assert not console.search(install), install


@pytest.mark.req("OP-01")
def test_each_private_key_is_mounted_read_only_into_its_own_client_only(
    compose: dict[str, Any],
) -> None:
    services = compose["services"]
    mounts: dict[str, dict[str, str]] = {}
    for name, service in services.items():
        for m in service.get("volumes", []):
            source, target, *mode = str(m).split(":")
            if source in CLIENT_KEYS.values():
                mounts.setdefault(name, {})[source] = f"{target}:{''.join(mode) or 'rw'}"
    makers = {"assist-api": "assist-api-key-init", "assist-gate": "assist-key-init"}
    assert set(mounts) == {
        *makers.values(),
        "assist-writer-init",
        "assist-key-publish",
        *CLIENT_KEYS,
    }
    for client, volume in CLIENT_KEYS.items():
        (target,) = mounts[client].values()
        assert list(mounts[client]) == [volume], client
        assert target.endswith(":ro"), client
        key_file = services[client]["environment"][KEY_ENV[client]]
        assert key_file == f"{target.removesuffix(':ro')}/client.pem", client
        assert not re.search(r"(WEB|GATE)_CLIENT_SECRET", " ".join(services[client]["environment"]))
        # Each key is made by a step that runs as its client, never read by another.
        maker = makers[client]
        assert volume in mounts[maker], client
        assert services[maker]["user"] == services[client]["user"], client
    assert all(t.endswith(":ro") for t in mounts["assist-key-publish"].values())
    for maker in makers.values():
        assert not any(t.endswith(":ro") for t in mounts[maker].values()), maker
    # The writer step only changes the owner of the api key's folder.
    assert list(mounts["assist-writer-init"]) == ["assist-api-client-key"]
    # The gate's key step writes where the image makes a directory for uid 10001.
    steps = " ".join(
        line.strip().rstrip("\\")
        for line in DOCKERFILE.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    for target in mounts["assist-key-init"].values():
        folder = target.split(":")[0]
        assert re.search(rf"mkdir -p [^&]*{re.escape(folder)}( |$)", steps), folder
        assert re.search(rf"chown 10001:10001 [^&]*{re.escape(folder)}( |$)", steps), folder
    env = services["assist-key-init"]["environment"]
    assert "ASSIST_WEB_CLIENT_KEY_DIR" not in env
    assert (
        env["ASSIST_GATE_CLIENT_KEY_DIR"]
        == mounts["assist-key-init"]["assist-gate-client-key"][:-3]
    )
    api_step = services["assist-api-key-init"]["environment"]
    assert (
        api_step["ASSIST_WEB_CLIENT_KEY_DIR"]
        == mounts["assist-api-key-init"]["assist-api-client-key"][:-3]
    )


@pytest.mark.req("OP-01")
def test_the_public_keys_reach_the_core_by_a_step_without_capabilities(
    compose: dict[str, Any],
) -> None:
    services = compose["services"]
    publish = services["assist-key-publish"]
    assert publish["command"] == ["assist-client-jwks"]
    assert publish["network_mode"] == "none"
    assert publish["cap_drop"] == ["ALL"] and "cap_add" not in publish
    assert publish["read_only"] is True
    assert publish["depends_on"] == {
        "assist-key-init": {"condition": "service_completed_successfully"},
        "assist-api-key-init": {"condition": "service_completed_successfully"},
    }
    (out,) = [m for m in publish["volumes"] if isinstance(m, dict)]
    assert out["source"] == "${PAPAIA_CONFIG_DIR:?set by the core}/addons/papaia-assist/keys"
    assert out["target"] == publish["environment"]["ASSIST_CLIENT_JWKS_DIR"]
    for client, step in (("assist-api", "assist-api-key-init"), ("assist-gate", "assist-key-init")):
        assert services[client]["depends_on"][step] == {
            "condition": "service_completed_successfully"
        }


def _mounts(service: dict[str, Any]) -> list[dict[str, Any]]:
    """Every mount of a service in the long form."""
    found = []
    for m in service.get("volumes", []):
        if isinstance(m, dict):
            found.append(m)
            continue
        source, target, *mode = str(m).split(":")
        found.append({"source": source, "target": target, "read_only": mode == ["ro"]})
    return found


@pytest.mark.req("OP-01", "SE-52")
def test_the_audit_certificate_reaches_assist_api_by_a_step_of_its_own(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # papaia-audit takes only certificates of its own ingest CA, never one of the
    # platform PKI: assist-api delivers with the certificate the core issues for
    # papaia-assist, which assist-audit-init copies for it (ADR 0051).
    services = compose["services"]
    step, api = services["assist-audit-init"], services["assist-api"]
    assert step["user"] == "0:0" and step["network_mode"] == "none"
    assert step["restart"] == "no" and step["read_only"] is True
    mounts = {m["target"]: m for m in _mounts(step)}
    # The folder of this source only, read-only, created when missing so that an
    # installation without the certificate starts; never the folder of every source.
    source = mounts["/audit-client"]
    assert source["source"] == AUDIT_CLIENTS
    assert source["read_only"] is True and source["bind"] == {"create_host_path": True}
    script = mounts["/etc/papaia-assist/audit"]
    assert script["source"] == "./integration/assist-audit" and script["read_only"] is True
    assert mounts["/audit-copy"] == {
        "source": AUDIT_COPY,
        "target": "/audit-copy",
        "read_only": False,
    }
    assert len(mounts) == 3
    assert step["entrypoint"] == ["/bin/sh", "/etc/papaia-assist/audit/copy-client.sh"]
    origin, copy, owner = step["command"]
    assert origin == "/audit-client" and copy == "/audit-copy/client"
    # The copy belongs to the account assist-api runs as.
    assert owner == api["user"] == CONFIG_OWNER
    (seen,) = [m for m in _mounts(api) if m["source"] == AUDIT_COPY]
    assert seen["read_only"] is True
    folder = api["environment"]["ASSIST_AUDIT_CLIENT_DIR"]
    assert folder == seen["target"] + copy.removeprefix("/audit-copy")
    assert api["depends_on"]["assist-audit-init"] == {"condition": "service_completed_successfully"}
    # No other service sees the copy or any folder of the core's audit store.
    for name, service in services.items():
        for m in _mounts(service):
            if m["source"] == AUDIT_COPY or "infra/audit" in str(m["source"]):
                assert name in ("assist-audit-init", "assist-api"), name
            if "infra/audit" in str(m["source"]):
                assert m["source"] == AUDIT_CLIENTS and name == "assist-audit-init", name
    # assist-api reaches papaia-audit on the add-on network the core attaches it to.
    assert "papaia-audit" in manifest["networks"]["attach"]
    assert "assist-front" in api["networks"]
    assert compose["networks"]["assist-front"]["name"] == manifest["networks"]["app_network"]
    notes = " ".join(manifest["install_notes"])
    assert "papaia-ctl audit cert papaia-assist" in notes
    assert "papaia-ctl addon start papaia-assist" in notes


@pytest.mark.req("OP-01")
def test_the_clients_of_the_identity_provider_trust_its_local_ca(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # The bundled identity provider serves OIDC_TOKEN_URL and OIDC_JWKS_URL with a
    # certificate of the core's local CA. Every service that calls them reads that CA
    # as SSL_CERT_FILE from the core's certificate folder; with an external identity
    # provider the core clears the variables listed under `local_ca_env`.
    services = compose["services"]
    clients = {
        name
        for name, service in services.items()
        if "ASSIST_OIDC_TOKEN_URL" in service.get("environment", {})
    }
    assert clients == set(CLIENT_KEYS)
    assert manifest["local_ca_env"] == {name: ["SSL_CERT_FILE"] for name in clients}
    certs = {
        "type": "bind",
        "source": "${PAPAIA_CONFIG_DIR:?set by the core}/certs",
        "target": "/certs",
        "read_only": True,
        "bind": {"create_host_path": False},
    }
    for name, service in services.items():
        env = service.get("environment", {})
        seen = [m for m in _mounts(service) if m["target"] == "/certs"]
        if name in clients:
            assert env["SSL_CERT_FILE"] == "/certs/local-ca.crt", name
            assert seen == [certs], name
        else:
            assert "SSL_CERT_FILE" not in env and not seen, name


@pytest.mark.req("OP-01")
def test_the_account_that_reads_the_preference_is_declared_and_has_no_secret(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # The realm sync turns off a service account no manifest declares. The declared
    # one gets one role, one audience and the effect read, and its key from the core.
    declared = [a for entry in manifest["exposes"] for a in entry.get("service_accounts", [])]
    account = dict(*declared)
    assert set(account.pop("purpose")) == {"de", "en"}
    assert account == {
        "id": "svc-assist-notify",
        "owner_sub": "${PAPAIA_ASSIST_NOTIFY_OWNER}",
        "deputy_sub": "${PAPAIA_ASSIST_NOTIFY_DEPUTY}",
        "roles": ["prefs-read"],
        "audiences": ["papaia-prefs"],
        "effects": ["read"],
        "realm_management_roles": [],
        "credential": "private_key_jwt",
    }
    seeded = ENV_EXAMPLE.read_text(encoding="utf-8")
    for name in ("PAPAIA_ASSIST_NOTIFY_OWNER", "PAPAIA_ASSIST_NOTIFY_DEPUTY"):
        assert f"\n{name}=CHANGE_ME\n" in seeded
        prompt = manifest["env_prompts"][name]
        assert prompt["type"] == "text" and "secret" not in prompt
        assert re.fullmatch(prompt["pattern"], "0b9f7a52-6f0e-4d5e-9d5b-1f2a3c4d5e6f")
        assert not re.fullmatch(prompt["pattern"], "anna")
    assert "NOTIFY_CLIENT_SECRET" not in seeded
    assert "NOTIFY_CLIENT_SECRET" not in COMPOSE.read_text(encoding="utf-8")
    # The folder, never the file: the core puts the key in after the start and
    # replaces it at a rotation. Only assist-api sees it.
    folder = {
        "type": "bind",
        "source": "${PAPAIA_CONFIG_DIR:?set by the core}"
        "/security/service-accounts/svc-assist-notify",
        "target": "/run/papaia-assist/notify-account",
        "read_only": True,
        "bind": {"create_host_path": False},
    }
    for name, service in compose["services"].items():
        env = service.get("environment", {})
        seen = [m for m in _mounts(service) if "/security/service-accounts" in m["source"]]
        if name == "assist-api":
            assert seen == [folder]
            assert service["user"] == CONFIG_OWNER
            assert env["ASSIST_NOTIFY_CLIENT_KEY_FILE"] == f"{folder['target']}/private-key.pem"
        else:
            assert not seen and "ASSIST_NOTIFY_CLIENT_KEY_FILE" not in env, name


@pytest.mark.req("OP-01")
def test_assist_api_reads_the_allow_list_the_core_writes_for_its_audience(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # The core writes one azp allow list per audience an add-on declares in `exposes`
    # to security/addon-azp/<audience>/ and replaces it by a rename. The service that
    # serves the audience mounts that folder read-only, never the file; without it the
    # exchanged token of the personal area (azp papaia-me) is refused.
    served = {
        entry["address"]["service"]: entry["audience"]
        for entry in manifest["exposes"]
        if "audience" in entry
    }
    assert served == {"assist-api": "assist-api"}
    folder = {
        "type": "bind",
        "source": "${PAPAIA_CONFIG_DIR:?set by the core}/security/addon-azp/assist-api",
        "target": "/run/papaia/security/azp",
        "read_only": True,
        "bind": {"create_host_path": False},
    }
    for name, service in compose["services"].items():
        env = service.get("environment", {})
        seen = [m for m in _mounts(service) if "/security/addon-azp/" in m["source"]]
        if name in served:
            assert seen == [folder], name
            assert env["ASSIST_AZP_ALLOWLIST"] == f"{folder['target']}/azp-allowlist.json"
        else:
            assert not seen and "ASSIST_AZP_ALLOWLIST" not in env, name


@pytest.mark.req("SE-03", "SE-56", "OP-01")
def test_the_core_mounts_the_revocation_list_into_the_one_service_that_checks_tokens(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    """ASS-03-A3: without the declaration the core mounts nothing and no list is checked."""
    assert manifest["revocations"] == ["assist-api"]
    # The core refuses a package that mounts the volume or names the folder itself.
    assert "papaia-security-state" not in str(compose)
    for name, service in compose["services"].items():
        env = service.get("environment") or {}
        assert not {"PAPAIA_REVOCATIONS_DIR", "ASSIST_REVOCATIONS_DIR"} & set(env), name
        # Only assist-api knows an allow list of clients, so only it takes tokens of persons.
        assert ("ASSIST_AZP_ALLOWLIST" in env) == (name == "assist-api"), name
