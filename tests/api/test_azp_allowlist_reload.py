"""The allow list of the realm sync, read again when the core replaces it (SE-56).

The core writes `azp-allowlist.json` for the audience `assist-api` once the add-on is
up and replaces it by a rename whenever a pairing changes. assist-api looks at the file
at most every 15 s and builds its check chain anew when it changed. A missing or
invalid file releases the own sign-in client alone (fail closed). The realm is a
stand-in here.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from standins.realm import API, ISSUER, StandInRealm

from app.api.auth import AuthError
from app.auth.audit import AuditLog
from app.auth.realm import (
    ALLOWLIST_RELOAD_S,
    AllowListFile,
    EndedSessions,
    RealmVerifier,
    ReloadingChain,
    realm_chain,
)
from app.services.main import realm_from_env

ME = "papaia-me"


class Clock:
    def __init__(self) -> None:
        self.now = time.time()

    def __call__(self) -> float:
        return self.now


def _write(folder: Path, document: Any) -> None:
    """As the core writes it: a new file next to the list, then a rename over it."""
    tmp = folder / ".azp-allowlist.json.new"
    text = document if isinstance(document, str) else json.dumps(document)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, folder / "azp-allowlist.json")


def _released(**clients: list[str]) -> dict[str, Any]:
    return {"version": 1, "audiences": {API: dict(clients)}}


class Api:
    """The check chain of assist-api over the list in `folder`, with its own clock."""

    def __init__(self, folder: Path) -> None:
        self.realm, self.clock = StandInRealm(), Clock()
        source = AllowListFile(folder / "azp-allowlist.json", own_client=API, clock=self.clock)
        audit = AuditLog(emit=lambda row: None)
        chain = ReloadingChain(
            lambda released: realm_chain(
                ISSUER, self.realm.keys(), allowlist=released, revocations=lambda: None, audit=audit
            ),
            source,
        )
        self.verifier = RealmVerifier(chain, ended=EndedSessions())

    def admits(self, azp: str) -> bool:
        try:
            self.verifier.verify(self.realm.token("sub-anna", azp=azp))
        except AuthError:
            return False
        return True

    def later(self) -> None:
        self.clock.now += ALLOWLIST_RELOAD_S


@pytest.mark.req("SE-56")
def test_a_pairing_written_after_the_start_is_admitted_within_one_interval(
    tmp_path: Path,
) -> None:
    _write(tmp_path, _released())  # the empty list the core writes before `up`
    api = Api(tmp_path)
    assert api.admits(API)
    assert not api.admits(ME)
    _write(tmp_path, _released(**{ME: ["read"]}))  # the realm sync after `up`
    assert not api.admits(ME), "looked at again only after the interval"
    api.later()
    assert api.admits(ME)
    assert api.admits(API)


@pytest.mark.req("SE-56")
def test_a_pairing_taken_off_the_list_is_refused_within_one_interval(tmp_path: Path) -> None:
    _write(tmp_path, _released(**{ME: ["read"]}))
    api = Api(tmp_path)
    assert api.admits(ME)
    _write(tmp_path, _released())
    api.later()
    assert not api.admits(ME)
    assert api.admits(API)


@pytest.mark.req("SE-56")
def test_a_missing_or_invalid_list_releases_the_own_client_alone(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("WARNING", logger="app.auth.realm"):
        api = Api(tmp_path)  # no file yet
        assert api.admits(API)
        assert not api.admits(ME)
        broken: list[Any] = [
            "{",
            [],
            {"version": 2, "audiences": {}},
            _released(**{ME: ["fly"]}),
            _released(**{"not a client": ["read"]}),
        ]
        for document in broken:
            _write(tmp_path, _released(**{ME: ["read"]}))
            api.later()
            assert api.admits(ME)
            _write(tmp_path, document)
            api.later()
            assert not api.admits(ME), document
            assert api.admits(API), document
        (tmp_path / "azp-allowlist.json").unlink()
        api.later()
        assert not api.admits(ME)
        assert api.admits(API)
    assert "own sign-in client only" in caplog.text
    assert ME not in caplog.text, "the log names no content of the list"


@pytest.mark.req("SE-56")
def test_a_list_the_check_chain_refuses_releases_the_own_client_alone(tmp_path: Path) -> None:
    # The kit refuses a list that releases the chain holder without an upstream origin.
    _write(tmp_path, _released(**{"papaia-data": ["read"], ME: ["read"]}))
    api = Api(tmp_path)
    assert api.admits(API)
    assert not api.admits(ME)
    _write(tmp_path, _released(**{ME: ["read"]}))
    api.later()
    assert api.admits(ME)


@pytest.mark.req("SE-56")
def test_the_start_goes_on_without_a_usable_list_and_stops_on_a_bad_issuer(
    tmp_path: Path,
) -> None:
    env = {"ASSIST_OIDC_ISSUER": ISSUER, "ASSIST_AZP_ALLOWLIST": str(tmp_path / "none.json")}
    assert isinstance(realm_from_env(env)[0], RealmVerifier)
    _write(tmp_path, "{")
    env["ASSIST_AZP_ALLOWLIST"] = str(tmp_path / "azp-allowlist.json")
    assert isinstance(realm_from_env(env)[0], RealmVerifier)
    with pytest.raises(SystemExit, match="ASSIST_OIDC_ISSUER"):
        realm_from_env({**env, "ASSIST_OIDC_ISSUER": "http://login.example.test/realms/papaia"})
