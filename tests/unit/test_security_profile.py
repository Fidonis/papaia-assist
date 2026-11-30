"""Security profile of the platform in Assist (SE-04, OP-11; ADR 0026)."""

from __future__ import annotations

import asyncio
import ssl
from pathlib import Path

import pytest
from standins.connect import StandInRegistry

from app.connectors.connect import ConnectClient, ConnectError
from app.security_profile import ProfileError, profile_of, registry_tls

BASE = {
    "ASSIST_CONNECT_URL": "https://connect:8443",
    "ASSIST_OIDC_ISSUER": "https://id.example.test/realms/papaia",
}


async def _token() -> str:
    return "svc-token"


@pytest.mark.req("SE-04")
def test_the_platform_profile_is_the_default_and_assist_may_only_be_stricter() -> None:
    assert profile_of({}) == "standard"
    assert profile_of({"PAPAIA_SECURITY_PROFILE": "kritis"}) == "kritis"
    assert profile_of({"ASSIST_SECURITY_PROFILE": "kritis"}) == "kritis"
    with pytest.raises(ProfileError):
        profile_of({"PAPAIA_SECURITY_PROFILE": "kritis", "ASSIST_SECURITY_PROFILE": "standard"})
    with pytest.raises(ProfileError):
        profile_of({"PAPAIA_SECURITY_PROFILE": "secret"})


@pytest.mark.req("SE-04")
def test_critical_infrastructure_refuses_weak_settings(tmp_path: Path) -> None:
    kritis = {**BASE, "PAPAIA_SECURITY_PROFILE": "kritis"}
    cert, key = tmp_path / "c.crt", tmp_path / "c.key"
    for bad, why in (
        ({**kritis, "ASSIST_CONNECT_URL": "http://connect:8080"}, "https"),
        ({**kritis, "ASSIST_OIDC_ISSUER": "http://id.example.test/realms/p"}, "issuer"),
        (kritis, "client certificate"),
        (
            {
                **kritis,
                "ASSIST_CONNECT_CLIENT_CERT": str(cert),
                "ASSIST_CONNECT_ALLOW_PLAINTEXT": "true",
            },
            "plain",
        ),
        ({"PAPAIA_SECURITY_PROFILE": "kritis", "ASSIST_IMAP_HOST": "mail"}, "registry"),
    ):
        with pytest.raises(ProfileError, match=why):
            registry_tls(bad)
    del key


@pytest.mark.req("SE-04")
@pytest.mark.sector("E-19")
def test_the_registry_is_reached_over_tls_1_3() -> None:
    ctx = registry_tls(BASE)
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3
    assert registry_tls({**BASE, "ASSIST_CONNECT_URL": "http://127.0.0.1:56520"}) is True


@pytest.mark.req("SE-04", "FA-11")
def test_credentials_for_a_server_without_tls_need_the_development_switch() -> None:
    reg = StandInRegistry()
    reg.add("anna-id", tls=False)

    async def go(allow: bool) -> None:
        c = ConnectClient(reg.client(), _token, service="assist", allow_plaintext=allow)
        [account] = await c.accounts("anna-id")
        await c.login("anna-id", account)

    with pytest.raises(ConnectError) as exc:
        asyncio.run(go(False))
    assert exc.value.code == "CONNECT-PLAINTEXT"
    asyncio.run(go(True))


@pytest.mark.req("SE-04", "SE-02")
def test_under_kritis_assist_never_falls_back_to_its_service_token() -> None:
    from app.security_profile import service_token_allowed  # noqa: PLC0415

    assert service_token_allowed({}) is True
    kritis = {"PAPAIA_SECURITY_PROFILE": "kritis"}
    with pytest.raises(ProfileError, match="gate"):
        service_token_allowed(kritis)
    assert service_token_allowed({**kritis, "ASSIST_GATE_URL": "https://gate:8443"}) is False


@pytest.mark.req("SE-04")
def test_the_grant_master_key_file_must_be_private(tmp_path: Path) -> None:
    import os  # noqa: PLC0415

    from app.auth.sealed import SealedStore  # noqa: PLC0415

    f = tmp_path / "master.key"
    with pytest.raises(ValueError, match="missing"):
        SealedStore.from_key_file(str(f))
    f.write_bytes(os.urandom(32))
    f.chmod(0o644)
    with pytest.raises(ValueError, match="others"):
        SealedStore.from_key_file(str(f))
    f.chmod(0o600)
    assert SealedStore.from_key_file(str(f)).key_version == 1
    f.write_bytes(os.urandom(16))
    with pytest.raises(ValueError):
        SealedStore.from_key_file(str(f))


@pytest.mark.req("SE-03")
def test_under_kritis_a_grant_lasts_only_a_window() -> None:
    from app.security_profile import grant_window_s  # noqa: PLC0415

    assert grant_window_s({}) is None  # standard: a standing grant
    assert grant_window_s({"ASSIST_APPROVAL_WINDOW_HOURS": "2"}) == 2 * 3600
    assert grant_window_s({"PAPAIA_SECURITY_PROFILE": "kritis"}) == 8 * 3600
    kritis = {"PAPAIA_SECURITY_PROFILE": "kritis", "ASSIST_APPROVAL_WINDOW_HOURS": "12"}
    assert grant_window_s(kritis) == 12 * 3600
    for bad in ("0", "25", "x"):
        with pytest.raises(ProfileError):
            grant_window_s({**kritis, "ASSIST_APPROVAL_WINDOW_HOURS": bad})


@pytest.mark.req("SE-03")
def test_an_organisation_may_require_the_persons_token_without_kritis() -> None:
    from app.security_profile import service_token_allowed  # noqa: PLC0415

    gate = {"ASSIST_GATE_URL": "http://gate"}
    assert service_token_allowed(gate)
    assert not service_token_allowed({**gate, "ASSIST_OWN_TOKEN_ONLY": "true"})
    with pytest.raises(ProfileError):
        service_token_allowed({"ASSIST_OWN_TOKEN_ONLY": "true"})  # needs the gate
    with pytest.raises(ProfileError):
        service_token_allowed({**gate, "ASSIST_OWN_TOKEN_ONLY": "yes"})
