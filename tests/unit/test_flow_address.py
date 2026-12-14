"""Flow's address from the platform catalog: the entry `flow.runs` (ASS-31, ASS-39; ADR 0065).

Flow offers its API to other modules only through its relay
`flow-module-relay:8080` on `<project>-papaia-flow-modules`. The core joins
assist-gate to that network and renders Flow's entry `flow.runs` into
`platform/services.json`; the assistant takes the relay's address from there,
never from a host name of its bundle. Checked on catalog files written as the
core writes them, not on a live system.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from papaia_kit.catalog import Entry, ServicesReader, content_hash
from standins.catalog import entry, operation, write

from app.services import main
from app.services.flow_address import ENTRY, flow_url_from_env, relay_url

RELAY = "http://flow-module-relay:8080/"
KRITIS_RELAY = "https://papaia-flow-api:8080/"
START = operation("start_run", effect="write", via="rest")


def flow_runs(**fields: Any) -> dict[str, Any]:
    """Flow's entry `flow.runs` as the core renders it (exposes v1, kind rest)."""
    out = entry(ENTRY, "flow", START, kind="rest")
    out["address"] = RELAY
    out.update(fields)
    out["content_hash"] = content_hash({k: v for k, v in out.items() if k != "content_hash"})
    return out


def unchecked(**fields: Any) -> Entry:
    """The entry as the gate would see it, whatever the kit's schema says of it."""
    data = flow_runs(**fields)
    return Entry(ENTRY, data["kind"], "flow", "1.0.0", None, data["content_hash"], data)


def url_of(path: Path, *entries: dict[str, Any]) -> str:
    write(path, *entries)
    catalog = ServicesReader(path).get()
    assert catalog is not None
    return relay_url(catalog.entry(ENTRY), client="assist-gate")


@pytest.mark.req("AR-09", "OP-01")
def test_the_address_is_the_relay_of_the_catalog_entry(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    assert url_of(path, flow_runs()) == "http://flow-module-relay:8080"
    # Under kritis the core renders the relay with https and the name its
    # certificate covers: scheme and host are taken as the entry names them.
    assert url_of(path, flow_runs(address=KRITIS_RELAY)) == "https://papaia-flow-api:8080"
    # A path of the entry is kept.
    assert url_of(path, flow_runs(address="http://flow-module-relay:8080/relay/")) == (
        "http://flow-module-relay:8080/relay"
    )
    # The gate is a named caller of the relay: an azp list that names it is fine.
    assert url_of(path, flow_runs(azp=["assist-gate", "papaia-me"])) == (
        "http://flow-module-relay:8080"
    )


@pytest.mark.req("AR-09", "SE-02")
@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "mcp"},
        {"identity": ["service"]},
        {"audience": "flow-admin"},
        {"azp": ["papaia-studio-gateway"]},
        {"address": "http://user:pw@flow-module-relay:8080/"},
        {"address": "http://flow-module-relay:8080/?to=elsewhere"},
        {"address": "http://flow-module-relay:8080/#x"},
        {"address": "http://flow-module-relay/"},
        {"address": "ftp://flow-module-relay:8080/"},
        {"address": "http://Flow_Relay:8080/"},
        {"address": "http://flow-module-relay:8080/a/../b"},
        {"address": "http://flow-module-relay:8080/" + "a" * 300},
        {"address": "http://flow-module-relay:99999/"},
    ],
)
def test_an_entry_that_does_not_fit_gives_no_address(fields: dict[str, Any]) -> None:
    # Checked here as well as by the kit's reader: either one refusing is enough.
    assert relay_url(unchecked(**fields), client="assist-gate") == ""


@pytest.mark.req("AR-09")
def test_without_the_entry_there_is_no_address(tmp_path: Path) -> None:
    other = entry("docs.archive", "mcp-docs", operation("search"))
    assert url_of(tmp_path / "services.json", other) == ""
    assert relay_url(None, client="assist-gate") == ""


def _env(path: Path, **extra: str) -> dict[str, str]:
    return {"ASSIST_PLATFORM_CATALOG": str(path), "ASSIST_GATE_URL": "https://g:8080", **extra}


@pytest.mark.req("AR-09", "SE-25", "OP-01")
def test_the_services_read_the_address_from_the_catalog_of_the_core(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    write(path, flow_runs())
    assert flow_url_from_env(_env(path)) == "http://flow-module-relay:8080"
    # #18: core 1.13 sets PAPAIA_PKI_DIR on every installation; under standard
    # the relay serves plain http as the entry says, so the scheme stays http.
    assert flow_url_from_env(_env(path, PAPAIA_PKI_DIR="/pki")) == "http://flow-module-relay:8080"
    # Flow is installed: workflows can be started and the levels allow up to approval.
    assert main.flow_start_enabled(_env(path)) is True
    assert main.flow_ceilings(_env(path))[1] is True
    # The development stack names Flow itself; the bundle never does.
    dev = _env(path, ASSIST_FLOW_URL="https://localhost:56843")
    assert flow_url_from_env(dev) == "https://localhost:56843"


@pytest.mark.req("AR-09", "SE-25")
def test_without_flow_nothing_of_flow_is_offered(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    # ASS-31-A4: no entry, no file, or a file the kit refuses: Flow is not there.
    write(path, entry("docs.archive", "mcp-docs", operation("search")))
    missing, broken = tmp_path / "missing.json", tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    for env in (_env(path), _env(missing), _env(broken), {"ASSIST_GATE_URL": "https://g:8080"}):
        assert flow_url_from_env(env) == ""
        assert main.flow_start_enabled(env) is False
        assert main.flow_ceilings(env)[1] is False
    # Without the gate nothing of Flow can be called, even with the entry.
    write(path, flow_runs())
    assert main.flow_start_enabled({"ASSIST_PLATFORM_CATALOG": str(path)}) is False


@pytest.mark.req("OP-11")
def test_kritis_reaches_flow_only_over_tls(tmp_path: Path) -> None:
    path = tmp_path / "services.json"
    write(path, flow_runs())
    kritis = _env(path, PAPAIA_SECURITY_PROFILE="kritis")
    with pytest.raises(SystemExit, match="kritis"):
        flow_url_from_env(kritis)
    with pytest.raises(SystemExit, match="kritis"):
        flow_url_from_env({**kritis, "ASSIST_FLOW_URL": "http://localhost:56843"})
    # The platform PKI does not turn a plain address of the entry into https.
    with pytest.raises(SystemExit, match="kritis"):
        flow_url_from_env({**kritis, "PAPAIA_PKI_DIR": "/pki"})
    # The entry as the core renders it under kritis.
    write(path, flow_runs(address=KRITIS_RELAY))
    assert flow_url_from_env({**kritis, "PAPAIA_PKI_DIR": "/pki"}) == (
        "https://papaia-flow-api:8080"
    )
    assert flow_url_from_env({**kritis, "ASSIST_FLOW_URL": "https://localhost:56843"}) == (
        "https://localhost:56843"
    )
