"""The add-on package reaches Flow through Flow's module relay (ASS-31, ASS-39; ADR 0065).

Flow offers its API to other modules only through `flow-module-relay:8080` on
the internal network `${PAPAIA_PROJECT:-papaia}-papaia-flow-modules`; joining
Flow's app network is refused. The manifest asks the core (contract generation
17) to join assist-gate, and only assist-gate, to that network. The address
comes from Flow's catalog entry `flow.runs`; the package names no host of Flow.
These checks need no running stack.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.ops.network import check_network

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "deploy" / "papaia-addon"
MODULES = "${PAPAIA_PROJECT:-papaia}-papaia-flow-modules"
JOIN = {"addon": "papaia-flow", "services": ["assist-gate"], "network": MODULES}
# The generation of the core that reads `networks.join_addons[].network`.
OFFER_GENERATION = 17
# Host names of Flow that must never be fixed in the package: the address is the
# catalog entry's, rendered by the core.
FLOW_HOSTS = re.compile(r"flow-module-relay|papaia-flow-api|flow-api|flow-engine|papaia-flow:")
# Services that read the platform catalog to learn whether Flow is installed.
CATALOG_READERS = {"assist-api", "assist-core", "assist-gate"}
CATALOG = "/etc/papaia-assist/platform/services.json"


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path
    return data


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    return _yaml(PACKAGE / "papaia-app.yaml")


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    return _yaml(PACKAGE / "docker-compose.yml")


@pytest.mark.req("AR-09", "OP-01")
def test_the_gate_alone_joins_the_modules_network_of_flow(manifest: dict[str, Any]) -> None:
    networks = manifest["networks"]
    assert networks["join_addons"] == [JOIN]
    # No other network of Flow or of another add-on: never Flow's app network.
    assert "${PAPAIA_PROJECT:-papaia}-papaia-flow-net" not in str(networks)
    assert "papaia-flow" not in str(networks["attach"])


@pytest.mark.req("OP-01")
def test_the_manifest_needs_the_generation_that_reads_the_offered_network(
    manifest: dict[str, Any],
) -> None:
    generations = manifest["requires"]["addon_api"]
    # Generations are additive. A core below 17 must refuse the manifest instead of
    # reading the entry as a join of Flow's app network; the one generation named
    # (20, the audit certificate) includes 17.
    assert len(generations) == 1
    assert generations[0] >= OFFER_GENERATION
    # Flow stays an optional neighbour: without it the assistant installs and starts.
    assert manifest["requires"]["addons"] == [{"name": "papaia-flow", "optional": True}]


@pytest.mark.req("AR-09", "OP-01")
def test_no_host_of_flow_is_fixed_in_the_package(compose: dict[str, Any]) -> None:
    for name, service in compose["services"].items():
        env = service.get("environment") or {}
        assert "ASSIST_FLOW_URL" not in env, name
        for key, value in env.items():
            assert not FLOW_HOSTS.search(str(value)), (name, key)
    example = (PACKAGE / ".env.example").read_text(encoding="utf-8")
    assert not FLOW_HOSTS.search(example)
    assert not re.search(r"^\s*(PAPAIA_ASSIST_)?FLOW_URL=", example, re.MULTILINE)


@pytest.mark.req("AR-09", "SE-25")
def test_the_services_learn_from_the_catalog_whether_flow_is_installed(
    compose: dict[str, Any],
) -> None:
    for name in CATALOG_READERS:
        service = compose["services"][name]
        assert service["environment"]["ASSIST_PLATFORM_CATALOG"] == CATALOG, name
        mounts = [m for m in service["volumes"] if isinstance(m, dict)]
        platform = [m for m in mounts if m.get("target") == "/etc/papaia-assist/platform"]
        assert platform == [
            {
                "type": "bind",
                "source": "${PAPAIA_CONFIG_DIR:?set by the core}/platform",
                "target": "/etc/papaia-assist/platform",
                "read_only": True,
                "bind": {"create_host_path": False},
            }
        ], name


@pytest.mark.req("OP-11")
def test_the_gate_checks_the_relay_with_the_ca_of_the_platform_pki(
    compose: dict[str, Any],
) -> None:
    env = compose["services"]["assist-gate"]["environment"]
    # Only with the platform PKI (kritis); without it the default trust store.
    assert env["ASSIST_FLOW_CA_FILE"] == "${PAPAIA_PKI_DIR:+/pki/papaia-assist/assist-gate/ca.crt}"
    mounts = [str(m) for m in compose["services"]["assist-gate"]["volumes"]]
    assert (
        "${PAPAIA_PKI_DIR:-./pki}/papaia-assist/assist-gate:/pki/papaia-assist/assist-gate:ro"
        in (mounts)
    )
    # The audience of the exchange is Flow's; the gate holds no service account for it.
    assert env.get("ASSIST_FLOW_AUDIENCE", "flow") == "flow"
    assert not [k for k in env if k.startswith("ASSIST_FLOW_") and re.search("SECRET|KEY", k)]


@pytest.mark.req("OP-02")
def test_no_other_service_of_the_assistant_reaches_flow(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    # The package itself declares neither network of Flow; the core adds the one
    # join for assist-gate when Flow is installed.
    names = {str(n.get("name", "")) for n in compose["networks"].values()}
    assert MODULES not in names
    assert "${PAPAIA_PROJECT:-papaia}-papaia-flow-net" not in names
    joined = {s for j in manifest["networks"]["join_addons"] for s in j["services"]}
    assert joined == {"assist-gate"}
    assert check_network(compose) == []


@pytest.mark.req("OP-01")
def test_the_network_table_names_the_gate_on_the_modules_network_of_flow() -> None:
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    rows = [
        line
        for line in readme.splitlines()
        if line.startswith("| `${PAPAIA_PROJECT}-papaia-flow-modules`")
    ]
    assert len(rows) == 1, rows
    assert "`assist-gate`" in rows[0]
    for other in ("assist-api", "assist-core", "assist-reader", "assist-timer", "assist-db"):
        assert other not in rows[0]
