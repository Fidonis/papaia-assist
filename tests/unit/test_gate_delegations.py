"""Delegations held by assist-gate (sicherheit 1.10, F-ASS-07; PLT-58, ME-14).

The gate redeems the code of a fresh sign-in, keeps the offline token sealed
with the declared purposes bound as associated data and revokes per purpose:
a purpose leaves the delegation alone, the last one ends the token at the
identity provider (RFC 7009), never through the consent of the client.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest
from standins.keycloak import offline_token

from app.auth.delegations import (
    DelegationError,
    GateDelegations,
    MemoryDelegationStore,
)
from app.auth.renewal import Renewed
from app.auth.sealed import SealedStore

NOW = 1_800_000_000.0
DAY = 86_400.0


class StandInProvider:
    """Code redemption and token revocation of the identity provider."""

    def __init__(self, sub: str = "anna", auth_time: float | None = NOW - 5) -> None:
        self.sub, self.auth_time = sub, auth_time
        self.issued: list[str] = []
        self.ended: list[str] = []
        self.tokens: list[str] = []  # to be issued in this order; else opaque ones

    async def redeem_claims(
        self, code: str, verifier: str, redirect_uri: str
    ) -> tuple[dict[str, Any], str]:
        n = len(self.issued)
        token = self.tokens[n] if self.tokens else f"offline-{n + 1}"
        self.issued.append(token)
        claims: dict[str, Any] = {"sub": self.sub}
        if self.auth_time is not None:
            claims["auth_time"] = self.auth_time
        return claims, token

    async def renew(self, offline: str) -> Renewed:
        return Renewed(f"access of {offline}", f"{offline}+")

    async def end(self, offline: str) -> bool:
        self.ended.append(offline)
        return True


def gate(provider: StandInProvider | None = None) -> tuple[GateDelegations, StandInProvider]:
    p = provider or StandInProvider()
    return (
        GateDelegations(
            MemoryDelegationStore(), SealedStore.with_new_master_key(), p, clock=lambda: NOW
        ),
        p,
    )


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def stored(g: GateDelegations, purpose: str, person: str = "anna") -> str | None:
    """The offline token as the gate keeps it for a purpose; nothing is renewed."""
    row = next((r for r in run(g.list(person)) if purpose in r.purposes), None)
    return None if row is None else run(g.sessions.open(row.held()))


def grant(g: GateDelegations, purposes: set[str], *, person: str = "anna", days: int = 180) -> Any:
    return run(
        g.grant(
            person,
            "code",
            "verifier",
            "https://a.example.org/cb",
            purposes=frozenset(purposes),
            max_days=days,
        )
    )


@pytest.mark.req("SE-03", "SE-04")
def test_a_grant_keeps_the_token_sealed_with_its_purposes_until_the_published_maximum() -> None:
    g, p = gate()
    d = grant(g, {"assist.event", "assist.tools"}, days=365)
    assert d.purposes == frozenset({"assist.event", "assist.tools"})
    assert (d.granted_at, d.expires_at) == (NOW, NOW + 365 * DAY)
    [row] = run(g.store.of("anna"))
    assert b"offline-1" not in row.sealed.ciphertext
    assert stored(g, "assist.event") == "offline-1"
    assert stored(g, "assist.room-check") is None


@pytest.mark.req("SE-04")
def test_purposes_widened_in_the_database_do_not_open() -> None:
    g, _ = gate()
    grant(g, {"assist.event"})
    store = g.store
    assert isinstance(store, MemoryDelegationStore)
    [row] = run(store.of("anna"))
    store.rows[row.id] = dataclasses.replace(
        row, purposes=frozenset({"assist.event", "assist.room-check"})
    )
    assert stored(g, "assist.room-check") is None
    assert stored(g, "assist.event") is None


@pytest.mark.req("SE-03")
def test_revoking_one_purpose_keeps_the_other_and_the_last_ends_the_token() -> None:
    g, p = gate()
    d = grant(g, {"assist.event", "assist.tools"})
    assert run(g.revoke("anna", d.id, "assist.tools")) is True
    assert stored(g, "assist.tools") is None
    assert stored(g, "assist.event") == "offline-1"
    assert p.ended == []  # the token stays valid for the remaining purpose
    assert run(g.revoke("anna", d.id, "assist.event")) is True
    assert p.ended == ["offline-1"] and run(g.store.of("anna")) == []


@pytest.mark.req("SE-03")
def test_a_separate_room_check_is_revoked_alone() -> None:
    g, p = gate()
    grant(g, {"assist.event"})
    room = grant(g, {"assist.room-check"})
    assert run(g.revoke("anna", room.id)) is True
    assert p.ended == ["offline-2"]
    assert stored(g, "assist.event") == "offline-1"


@pytest.mark.req("SE-03")
def test_a_new_grant_of_the_same_purposes_replaces_and_ends_the_old_token() -> None:
    p = StandInProvider()
    p.tokens = [offline_token("one browser"), offline_token("another")]
    g, _ = gate(p)
    grant(g, {"assist.event"})
    grant(g, {"assist.event"})
    assert p.ended == [p.tokens[0]]
    assert stored(g, "assist.event") == p.tokens[1]


@pytest.mark.req("SE-03")
def test_a_replaced_token_that_names_no_session_is_left_to_run_out() -> None:
    g, p = gate()  # ending it could end the new grant: nobody can tell
    grant(g, {"assist.event"})
    grant(g, {"assist.event"})
    assert p.ended == [] and stored(g, "assist.event") == "offline-2"


@pytest.mark.req("SE-03", "SE-56")
def test_only_the_person_revokes_and_an_unknown_purpose_is_refused() -> None:
    g, p = gate()
    d = grant(g, {"assist.event"})
    assert run(g.revoke("bert", d.id)) is False
    with pytest.raises(DelegationError):
        run(g.revoke("anna", d.id, "flow.run"))
    assert stored(g, "assist.event") == "offline-1" and p.ended == []


@pytest.mark.req("SE-03")
@pytest.mark.parametrize(
    ("provider", "purposes", "days"),
    [
        (StandInProvider(sub="bert"), {"assist.event"}, 180),  # another person's code
        (StandInProvider(auth_time=None), {"assist.event"}, 180),  # no sign-in time
        (StandInProvider(auth_time=NOW - 301), {"assist.event"}, 180),  # sign-in not fresh
        (None, {"flow.run"}, 180),  # Flow holds its own purpose
        (None, set(), 180),
        (None, {"assist.event"}, 366),
        (None, {"assist.event"}, 0),
    ],
)
def test_a_grant_the_rules_do_not_allow_keeps_nothing(
    provider: StandInProvider | None, purposes: set[str], days: int
) -> None:
    g, p = gate(provider)
    with pytest.raises(DelegationError):
        grant(g, purposes, days=days)
    assert run(g.store.of("anna")) == [] and run(g.store.of("bert")) == []
    assert p.ended == p.issued  # a redeemed token is ended at once


@pytest.mark.req("SE-03")
def test_an_expired_delegation_is_not_handed_out() -> None:
    clock = [NOW]
    p = StandInProvider()
    g = GateDelegations(
        MemoryDelegationStore(), SealedStore.with_new_master_key(), p, clock=lambda: clock[0]
    )
    run(
        g.grant(
            "anna",
            "c",
            "v",
            "https://a.example.org/cb",
            purposes=frozenset({"assist.event"}),
            max_days=1,
        )
    )
    clock[0] = NOW + DAY + 1
    assert stored(g, "assist.event") is None
