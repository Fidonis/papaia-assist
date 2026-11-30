"""The reader of foreign content in the add-on package (ASS-35-A1, AR-04, OP-02).

`assist-reader` is the only service that gives foreign content to a model. In the
package it sits on two internal networks: the isolated network the core joins with
the model gateway and nothing else (`networks.isolated`, contract generation 16),
and a network shared with assist-core alone, which sends it the text to read. It
holds no client secret, no grant, no database address and reaches neither the gate
nor a tool server; the gate, which holds the tokens, has no model key.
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
READER = "assist-reader"
READER_NET = "assist-reader-net"
READER_CALL = "assist-reader-call"
ISOLATED = "${PAPAIA_PROJECT:-papaia}-papaia-assist-reader-net"
# The only environment the reader gets: the model gateway, its alias and the ceiling,
# the security profile and the PKI directory of internal TLS.
READER_ENV = {
    "PAPAIA_SECURITY_PROFILE",
    "PAPAIA_PKI_DIR",
    "ASSIST_LITELLM_URL",
    "ASSIST_LITELLM_KEY",
    "ASSIST_READER_MODEL",
    "ASSIST_MODEL_MAX_CLASS",
}
# What the reader must never hold: a database address, a client or caller secret,
# a grant, a token endpoint or the address of the gate, the API or a tool server.
FORBIDDEN = re.compile(r"DSN|SECRET|PASSWORD|CLIENT|GRANT|OIDC|GATE|INLET|_URL$")
# Services of the package that call tool servers, hold tokens or keep data.
DATA_SIDE = {"assist-api", "assist-gate", "assist-db", "assist-timer", "assist-migrate"}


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


def _members(compose: dict[str, Any], network: str) -> set[str]:
    return {n for n, s in compose["services"].items() if network in s.get("networks", [])}


@pytest.mark.req("AR-04", "OP-02")
def test_the_manifest_asks_the_core_for_a_network_with_the_model_gateway_alone(
    manifest: dict[str, Any],
) -> None:
    networks = manifest["networks"]
    assert networks["isolated"] == [{"network": ISOLATED, "attach": ["litellm"]}]
    # Generation 16 is the one that reads `networks.isolated`; an older core refuses.
    # Generations are additive: a later one named alone includes it.
    assert max(manifest["requires"]["addon_api"]) >= 16  # noqa: PLR2004
    assert networks["app_network"] != ISOLATED


@pytest.mark.req("AR-04", "OP-02")
def test_the_isolated_network_is_internal_and_holds_only_the_reader(
    compose: dict[str, Any],
) -> None:
    net = compose["networks"][READER_NET]
    # The core refuses an isolated network that is not created internal under its name.
    assert net == {"name": ISOLATED, "internal": True}
    # The core adds the model gateway; from the package only the reader joins.
    assert _members(compose, READER_NET) == {READER}


@pytest.mark.req("AR-04", "OP-02")
def test_the_reader_is_reached_by_assist_core_alone(compose: dict[str, Any]) -> None:
    assert compose["networks"][READER_CALL] == {"internal": True}
    assert _members(compose, READER_CALL) == {READER, "assist-core"}
    core = compose["services"]["assist-core"]["environment"]
    assert core["ASSIST_READER_URL"] == "http${PAPAIA_PKI_DIR:+s}://assist-reader:8080"


@pytest.mark.req("AR-04", "OP-02")
def test_the_reader_has_no_network_to_the_gate_tool_servers_or_the_database(
    manifest: dict[str, Any], compose: dict[str, Any]
) -> None:
    reader = compose["services"][READER]
    assert set(reader["networks"]) == {READER_NET, READER_CALL}
    for name in DATA_SIDE:
        shared = set(reader["networks"]) & set(compose["services"][name].get("networks", []))
        assert shared == set(), name
    # Not on the add-on network the core attaches its proxy, identity provider,
    # audit and mail relay to.
    app = [
        k
        for k, n in compose["networks"].items()
        if n.get("name") == manifest["networks"]["app_network"]
    ]
    assert set(app).isdisjoint(reader["networks"])
    assert check_network(compose) == []


@pytest.mark.req("AR-04", "SE-04")
def test_the_reader_holds_no_secret_no_grant_and_no_database(compose: dict[str, Any]) -> None:
    reader = compose["services"][READER]
    env = reader["environment"]
    assert set(env) == READER_ENV
    holds = [k for k in env if FORBIDDEN.search(k) and k != "ASSIST_LITELLM_URL"]
    assert holds == []
    assert env["ASSIST_LITELLM_URL"] == "http://litellm:4000"
    # The module key of the model gateway is the only key; the core makes it.
    assert env["ASSIST_LITELLM_KEY"] == "${PAPAIA_MODEL_KEY:?set by papaia-ctl addon start}"
    values = " ".join(str(v) for v in env.values())
    assert not re.search(r"postgresql://|assist-gate|assist-api|assist-db|keycloak", values)
    # Only its own PKI directory; no key volume, no erasure journal, no platform catalog.
    mounts = [str(m) for m in reader.get("volumes", [])]
    assert mounts == [
        "${PAPAIA_PKI_DIR:-./pki}/papaia-assist/assist-reader:/pki/papaia-assist/assist-reader:ro"
    ]
    assert reader["command"] == ["assist-reader"]
    assert "depends_on" not in reader


@pytest.mark.req("SE-04")
def test_the_service_that_holds_tokens_has_no_model_key(compose: dict[str, Any]) -> None:
    gate = compose["services"]["assist-gate"]
    assert [k for k in gate["environment"] if "LITELLM" in k or "MODEL" in k] == []
    assert not re.search(r"MODEL_KEY|litellm", " ".join(map(str, gate["environment"].values())))
