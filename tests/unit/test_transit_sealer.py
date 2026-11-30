"""The gate's master key in OpenBao Transit instead of a file (SE-04; ADR 0027).

Checked against a stand-in of Transit; tests/live/test_transit_live.py runs
against the development OpenBao.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest
from standins.transit import StandInTransit, sealer

from app.auth.sealed import SealError
from app.auth.transit import TransitError, TransitSealer, sealer_from_env


def run(coro: Any) -> Any:
    return asyncio.run(coro)


@pytest.mark.req("SE-04")
def test_the_data_key_is_wrapped_by_transit_and_bound_to_the_grant() -> None:
    t = StandInTransit()
    s = sealer(t)
    row = run(s.seal(grant_id="g1", person="anna", target="papaia-connect", secret=b"off-1"))
    assert b"off-1" not in row.ciphertext + row.wrapped_key
    assert row.wrapped_key.startswith(b"vault:v1:") and row.key_version == 1
    assert run(s.open(row, grant_id="g1", person="anna", target="papaia-connect")) == b"off-1"
    with pytest.raises(SealError):
        run(s.open(row, grant_id="g1", person="ben", target="papaia-connect"))
    assert t.calls == ["encrypt", "decrypt", "decrypt"]


@pytest.mark.req("SE-04")
def test_a_refused_transit_stops_the_use_and_names_no_secret() -> None:
    t = StandInTransit()
    s = sealer(t)
    row = run(s.seal(grant_id="g1", person="anna", target="r", secret=b"off-1"))
    t.token = "other"
    with pytest.raises(TransitError) as exc:
        run(s.open(row, grant_id="g1", person="anna", target="r"))
    assert "off-1" not in str(exc.value) and "t-ok" not in str(exc.value)


@pytest.mark.req("SE-04")
def test_the_key_provider_follows_the_profile(tmp_path: Path) -> None:
    key = tmp_path / "master.key"
    key.write_bytes(os.urandom(32))
    key.chmod(0o600)
    token = tmp_path / "bao-token"
    token.write_text("t-ok\n")
    token.chmod(0o600)
    base = {"ASSIST_GRANT_KEY_DIR": str(tmp_path)}
    assert not isinstance(sealer_from_env(base), TransitSealer)  # file, as before
    bao = {
        **base,
        "ASSIST_GRANT_KEY_PROVIDER": "openbao",
        "ASSIST_OPENBAO_URL": "https://bao.example.test",
        "ASSIST_OPENBAO_TOKEN_FILE": str(token),
    }
    assert isinstance(sealer_from_env(bao), TransitSealer)
    kritis = {"PAPAIA_SECURITY_PROFILE": "kritis"}
    with pytest.raises(ValueError, match="kritis"):
        sealer_from_env({**base, **kritis})  # no key file under kritis
    with pytest.raises(ValueError, match="https"):
        sealer_from_env({**bao, **kritis, "ASSIST_OPENBAO_URL": "http://bao:8200"})
    assert isinstance(sealer_from_env({**bao, **kritis}), TransitSealer)
    token.chmod(0o644)
    with pytest.raises(ValueError, match="others"):
        sealer_from_env(bao)
    with pytest.raises(ValueError, match="ASSIST_GRANT_KEY_PROVIDER"):
        sealer_from_env({**base, "ASSIST_GRANT_KEY_PROVIDER": "hsm"})
