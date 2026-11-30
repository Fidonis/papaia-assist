"""Fully local operation of the compose files (ASS-38-A2, OP-01, OP-02).

No service of the assistant hangs on a network with a way out. Both compose
files that start the assistant are read: the add-on package the core installs
and the profile `assist` of the local checks. Every network is internal, no
service publishes a port, takes the host's network or names a resolver or host
of its own, and every address a service is configured with names a service of
the file or one the core attaches. The one way out is the mail exit: assist-api
sends through the platform's mail relay `smtp-relay`, which the core attaches
to the add-on network and which delivers to the configured mail server.
ASS-38-A1 (a capture at the host boundary while the stack runs) is the joint
acceptance test of the platform.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "deploy" / "papaia-addon" / "docker-compose.yml"
MANIFEST = ROOT / "deploy" / "papaia-addon" / "papaia-app.yaml"
PROFILE = ROOT / "docker" / "assist" / "compose.yaml"
# The services of the core the add-on network carries (manifest `attach`). Only
# the mail relay leads outside, and only to the mail server the operator set up.
CORE_ATTACHED = {"nginx-proxy-manager", "keycloak", "litellm", "papaia-audit", "prefs", "me-web"}
MAIL_EXIT = "smtp-relay"
# The profile of the local checks joins the development Keycloak and LiteLLM.
PROFILE_NEIGHBOURS = {"keycloak", "litellm"}
# Settings of a service that may name a host, and the expansion syntax of compose.
EXPANSION = re.compile(r"\$\{[^}]*\}")
NO_WAY_OUT = ("ports", "extra_hosts", "dns", "dns_search", "links", "external_links")


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path
    return data


def _hosts(value: object) -> set[str]:
    """Hosts named in one setting, read as compose leaves it with every variable unset."""
    text = EXPANSION.sub(_default, str(value))
    hosts = set()
    for match in re.finditer(r"[a-z][a-z0-9+.-]*://[^\s,]+", text):
        host = urlsplit(match.group(0)).hostname
        if host:
            hosts.add(host)
    return hosts


def _default(match: re.Match[str]) -> str:
    # ${VAR:-default} and ${VAR-default} give the default; ${VAR:+x}, ${VAR:?e} and ${VAR} nothing.
    inner = match.group(0)[2:-1]
    for sep in (":-", "-"):
        name, found, default = inner.partition(sep)
        if found and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            return default
    return ""


def _environment(service: dict[str, Any]) -> dict[str, str]:
    env = service.get("environment") or {}
    if isinstance(env, list):
        return dict(str(item).partition("=")[::2] for item in env)
    return {str(k): str(v) for k, v in env.items()}


@pytest.fixture(scope="module", params=[PACKAGE, PROFILE], ids=["package", "profile"])
def compose(request: pytest.FixtureRequest) -> dict[str, Any]:
    return _yaml(request.param)


@pytest.mark.req("OP-02")
def test_every_network_of_the_assistant_is_internal(compose: dict[str, Any]) -> None:
    networks = compose["networks"]
    assert networks
    for name, network in networks.items():
        assert network.get("internal") is True, name
        assert not network.get("external"), name
        assert network.get("driver", "bridge") == "bridge", name


@pytest.mark.req("OP-01", "OP-02")
def test_no_service_has_a_way_out_of_its_own(compose: dict[str, Any]) -> None:
    declared = set(compose["networks"])
    for name, service in compose["services"].items():
        for key in NO_WAY_OUT:
            assert key not in service, (name, key)
        mode = service.get("network_mode")
        if mode is not None:
            # Steps without any network (key steps, erasure set-up) only.
            assert mode == "none", name
            assert "networks" not in service, name
            continue
        networks = service.get("networks")
        assert networks, name
        assert set(networks) <= declared, name


@pytest.mark.req("OP-02")
def test_every_address_names_a_service_of_the_file_or_one_the_core_attaches() -> None:
    for path, neighbours in ((PACKAGE, CORE_ATTACHED | {MAIL_EXIT}), (PROFILE, PROFILE_NEIGHBOURS)):
        services = _yaml(path)["services"]
        allowed = set(services) | neighbours
        named = {
            (name, key, host)
            for name, service in services.items()
            for key, value in _environment(service).items()
            for host in _hosts(value)
        }
        assert named, path.name
        assert {n for n in named if n[2] not in allowed} == set(), path.name


@pytest.mark.req("OP-02")
def test_the_core_attaches_no_service_with_a_way_out_but_the_mail_relay() -> None:
    networks = _yaml(MANIFEST)["networks"]
    assert set(networks["attach"]) == CORE_ATTACHED | {MAIL_EXIT}
    # The reader's isolated network carries the model gateway alone (ASS-35).
    assert [n["attach"] for n in networks["isolated"]] == [["litellm"]]
    assert "egress" not in networks


@pytest.mark.req("OP-02")
def test_mail_leaves_only_through_the_configured_mail_relay() -> None:
    services = _yaml(PACKAGE)["services"]
    senders = {name for name, s in services.items() if "ASSIST_SMTP_HOST" in _environment(s)}
    assert senders == {"assist-api"}
    env = _environment(services["assist-api"])
    # No mail server is built in: without a setting, nothing is sent.
    assert env["ASSIST_SMTP_HOST"] == "${PAPAIA_ASSIST_SMTP_HOST:-}"
    assert _hosts(env["ASSIST_SMTP_HOST"]) == set()
    # The relay is on the add-on network, the only one assist-api shares with the core.
    assert "assist-front" in services["assist-api"]["networks"]
    for name, service in services.items():
        mail_keys = {k for k in _environment(service) if "SMTP" in k or "IMAP" in k}
        assert name == "assist-api" or not mail_keys, (name, mail_keys)
