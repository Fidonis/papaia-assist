"""Delegation (SE-40) and no insight for superiors, break-glass (SE-41)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.core.delegation import (
    BreakGlass,
    ContentGuard,
    DelegationError,
    Delegations,
)
from app.core.governance import Chain

NOW = datetime(2026, 11, 17, 9)
RIGHTS = {
    "anna": frozenset({"mail.read", "calendar.read", "mail.draft"}),
    "ben": frozenset({"mail.read", "calendar.read"}),
    "carl": frozenset({"mail.read"}),
}


def d() -> Delegations:
    return Delegations(rights=lambda p: RIGHTS.get(p, frozenset()), chain=Chain())


@pytest.mark.req("SE-40")
@pytest.mark.sector("E-15", "G-12", "N-14")
def test_delegation_within_own_rights_is_logged_as_x_for_y() -> None:
    reg = d()
    g = reg.create(
        "anna",
        "ben",
        frozenset({"mail.read", "calendar.read"}),
        until=NOW + timedelta(days=14),
        now=NOW,
    )
    assert reg.may("ben", "calendar.read", for_person="anna", now=NOW)
    entry = reg.act("ben", "calendar.read", for_person="anna", now=NOW)
    assert entry.facts["as"] == "ben für anna"
    assert g.memory_excluded
    assert not reg.may("ben", "memory.read", for_person="anna", now=NOW)


@pytest.mark.req("SE-40")
@pytest.mark.parametrize(
    ("args", "code"),
    [
        (("anna", "ben", frozenset({"payment.execute"}), 14), "ASSIST-DELEGATION-RIGHTS"),
        (("anna", "ben", frozenset({"mail.draft"}), 14), "ASSIST-DELEGATION-RIGHTS"),  # ben lacks
        (("anna", "ben", frozenset({"mail.read"}), 91), "ASSIST-DELEGATION-PERIOD"),
        (("anna", "anna", frozenset({"mail.read"}), 14), "ASSIST-DELEGATION-PERSON"),
        (("anna", "ben", frozenset({"memory.read"}), 14), "ASSIST-DELEGATION-RIGHTS"),
    ],
)
@pytest.mark.sector("E-15", "G-12", "N-13")
def test_delegation_beyond_own_rights_or_period_is_refused(
    args: tuple[str, str, frozenset[str], int], code: str
) -> None:
    frm, to, rights, days = args
    with pytest.raises(DelegationError) as err:
        d().create(frm, to, rights, until=NOW + timedelta(days=days), now=NOW)
    assert err.value.code == code


@pytest.mark.req("SE-40")
@pytest.mark.sector("N-13")
def test_passing_on_a_delegation_is_refused_and_one_deputy_only() -> None:
    reg = d()
    reg.create("anna", "ben", frozenset({"mail.read"}), until=NOW + timedelta(days=5), now=NOW)
    with pytest.raises(DelegationError) as err:
        reg.create(
            "ben",
            "carl",
            frozenset({"mail.read"}),
            until=NOW + timedelta(days=5),
            now=NOW,
            on_behalf_of="anna",
        )
    assert err.value.code == "ASSIST-DELEGATION-CHAIN"
    with pytest.raises(DelegationError) as err:
        reg.create("anna", "carl", frozenset({"mail.read"}), until=NOW + timedelta(days=5), now=NOW)
    assert err.value.code == "ASSIST-DELEGATION-ONE"
    assert not reg.may("carl", "mail.read", for_person="anna", now=NOW)
    assert not reg.may("ben", "mail.read", for_person="anna", now=NOW + timedelta(days=6))


@pytest.mark.req("SE-41")
@pytest.mark.sector("N-01")
def test_admin_and_superior_get_a_refusal_on_contents() -> None:
    guard = ContentGuard(BreakGlass(Chain()))
    for viewer, roles in (("erik", frozenset({"assist-admin"})), ("fritz", frozenset({"lead"}))):
        with pytest.raises(PermissionError) as err:
            guard.read(viewer, roles, owner="anna", now=NOW)
        assert err.value.code == "ASSIST-CONTENT-PRIVATE"  # type: ignore[attr-defined]
    guard.read("anna", frozenset(), owner="anna", now=NOW)


@pytest.mark.req("SE-41")
def test_break_glass_needs_reason_second_person_limit_and_tells_the_person() -> None:
    chain = Chain()
    bg = BreakGlass(chain)
    with pytest.raises(PermissionError):
        bg.activate(
            "erik", frozenset({"assist-admin"}), owner="anna", reason="Prüfung", minutes=60, now=NOW
        )  # admin alone cannot activate
    with pytest.raises(PermissionError):
        bg.activate(
            "gina", frozenset({"assist-breakglass"}), owner="anna", reason="", minutes=60, now=NOW
        )
    with pytest.raises(PermissionError):
        bg.activate(
            "gina",
            frozenset({"assist-breakglass"}),
            owner="anna",
            reason="Verdacht",
            minutes=241,
            now=NOW,
        )
    a = bg.activate(
        "gina",
        frozenset({"assist-breakglass"}),
        owner="anna",
        reason="Verdacht auf Abfluss",
        minutes=60,
        now=NOW,
    )
    guard = ContentGuard(bg)
    with pytest.raises(PermissionError):
        guard.read("gina", frozenset({"assist-breakglass"}), owner="anna", now=NOW)  # unconfirmed
    with pytest.raises(PermissionError):
        bg.confirm(a.id, "gina", frozenset({"assist-breakglass"}), reason="ok", now=NOW)
    bg.confirm(a.id, "erik", frozenset({"assist-admin"}), reason="bestätigt", now=NOW)
    guard.read("gina", frozenset({"assist-breakglass"}), owner="anna", now=NOW)
    with pytest.raises(PermissionError):
        guard.read(
            "gina", frozenset({"assist-breakglass"}), owner="anna", now=NOW + timedelta(minutes=61)
        )
    kinds = [e.kind for e in chain.entries]
    assert kinds[:2] == ["breakglass.activated", "breakglass.confirmed"]
    assert "breakglass.content_viewed" in kinds
    assert bg.notices == [("anna", a.id)]
    assert all("Verdacht" not in str(e.facts) for e in chain.entries)
