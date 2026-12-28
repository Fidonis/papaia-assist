"""Every approval follows the platform's four-eyes setting (OPS-18, E-18, Ä-52; ADR 0071).

`approvals.four_eyes` in the platform catalog is the one switch: off, the
requesting person approves a mandate or company profile version, a role for a
service identity or her own emergency access alone, and the governance chain
records `selbstfreigabe`; on, and always in profile `kritis`, a second person
is needed. No catalog or an unreadable one keeps the second person. Role,
reason and time limit stay checked whatever the setting says.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.catalog import Catalog, parse_services
from standins.catalog import document

from app.auth.service_identity import IdentityError, RoleGrants
from app.core.company import ProfileError, ProfileStore
from app.core.delegation import BreakGlass, ContentGuard, DelegationError
from app.core.governance import Chain
from app.core.levels import default_ceilings
from app.core.mandate import MandateError, MandateStore

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
ROLE = "src:wiki-vertrieb"
BREAKGLASS = frozenset({"assist-breakglass"})

MANDATE = """
apiVersion: assist.papaia/v1
kind: Mandate
metadata: {name: mira, principal: person:anna, responsible: anna}
spec:
  displayName: Mira
  disclosure: true
  instruction: Du unterstützt Anna im Vertrieb.
  companyProfile: musterbau
  sources: [wiki:vertrieb]
  channels: [web]
"""

PROFILE = """
apiVersion: assist.papaia/v1
kind: CompanyProfile
metadata: {name: musterbau}
spec:
  company: Musterbau GmbH
  hours: Mo-Fr 8-17 Uhr
"""


def catalog(**extra: Any) -> Catalog:
    return parse_services(json.dumps({**document(), **extra}).encode())


def _broken() -> Catalog | None:
    raise OSError("unreadable")


Source = Callable[[], Catalog | None]

OFF: dict[str, Source] = {
    "off": lambda: catalog(approvals={"four_eyes": "off"}),
    "default": catalog,
}
ON: dict[str, Source] = {
    "on": lambda: catalog(approvals={"four_eyes": "on"}),
    "kritis": lambda: catalog(security_profile="kritis", approvals={"four_eyes": "off"}),
    "no-catalog": lambda: None,
    "unreadable": _broken,
}
EVERY: dict[str, Source] = {**OFF, **ON}


# Each approval: (source, chain) -> run it with `by` as approver, after
# `dora` requested it. Returns whether it took effect.
def _mandate(source: Source, chain: Chain, by: str) -> bool:
    store = MandateStore(catalog=source, chain=chain)
    version = store.propose(MANDATE, author="dora", ceilings=default_ceilings())
    store.approve("mira", version, approver=by)
    return store.effective("mira") == version


def _profile(source: Source, chain: Chain, by: str) -> bool:
    store = ProfileStore(catalog=source, chain=chain)
    version = store.propose(PROFILE, author="dora")
    store.approve("musterbau", version, approver=by)
    effective = store.effective("musterbau")
    return effective is not None and effective[0] == version


def _role(source: Source, chain: Chain, by: str) -> bool:
    grants = RoleGrants(chain, {ROLE: "dora"}, catalog=source)
    grants.request("empfang", ROLE, by="dora")
    grants.confirm("empfang", ROLE, by=by)
    return grants.roles("empfang") == {ROLE}


def _breakglass(source: Source, chain: Chain, by: str) -> bool:
    bg = BreakGlass(chain, catalog=source)
    a = bg.activate("dora", BREAKGLASS, owner="anna", reason="Verdacht", minutes=60, now=NOW)
    bg.confirm(a.id, by, BREAKGLASS, reason="bestätigt", now=NOW)
    ContentGuard(bg).read("dora", BREAKGLASS, owner="anna", now=NOW)
    return a.confirmed_by == by


APPROVALS: dict[str, tuple[Callable[[Source, Chain, str], bool], str, str]] = {
    "mandate": (_mandate, "mandate.approved", "ASSIST-MANDATE-SELF-APPROVAL"),
    "profile": (_profile, "profile.approved", "ASSIST-MANDATE-SELF-APPROVAL"),
    "role": (_role, "role.granted", "ASSIST-MANDATE-SELF-APPROVAL"),
    "breakglass": (_breakglass, "breakglass.confirmed", "ASSIST-BREAKGLASS-SECOND"),
}


def _entry(chain: Chain, kind: str) -> dict[str, str]:
    found = [e for e in chain.entries if e.kind == kind]
    assert len(found) == 1
    return found[0].facts


@pytest.mark.req("FA-71", "FA-44", "SE-05", "SE-41")
@pytest.mark.parametrize("approval", APPROVALS)
@pytest.mark.parametrize("setting", OFF)
def test_with_four_eyes_off_the_requesting_person_approves_alone(
    approval: str, setting: str
) -> None:
    run, kind, _ = APPROVALS[approval]
    chain = Chain()
    assert run(OFF[setting], chain, "dora")
    assert _entry(chain, kind)["selbstfreigabe"] == "true"
    chain.verify()


@pytest.mark.req("FA-71", "FA-44", "SE-05", "SE-41")
@pytest.mark.parametrize("approval", APPROVALS)
@pytest.mark.parametrize("setting", ON)
def test_with_four_eyes_on_the_requesting_person_is_refused(approval: str, setting: str) -> None:
    run, kind, code = APPROVALS[approval]
    chain = Chain()
    with pytest.raises((MandateError, ProfileError, IdentityError, DelegationError)) as refused:
        run(ON[setting], chain, "dora")
    assert getattr(refused.value, "code", None) == code
    assert not [e for e in chain.entries if e.kind == kind]


@pytest.mark.req("FA-71", "FA-44", "SE-05", "SE-41")
@pytest.mark.parametrize("approval", APPROVALS)
@pytest.mark.parametrize("setting", EVERY)
def test_a_second_person_approves_whatever_the_setting_and_no_flag_is_set(
    approval: str, setting: str
) -> None:
    run, kind, _ = APPROVALS[approval]
    chain = Chain()
    assert run(EVERY[setting], chain, "gerd")
    assert "selbstfreigabe" not in _entry(chain, kind)


@pytest.mark.req("SE-41")
def test_with_four_eyes_off_the_activating_person_still_needs_a_confirming_role() -> None:
    bg = BreakGlass(Chain(), catalog=OFF["off"])
    a = bg.activate("dora", BREAKGLASS, owner="anna", reason="Verdacht", minutes=60, now=NOW)
    with pytest.raises(DelegationError) as refused:
        bg.confirm(a.id, "dora", frozenset({"lead"}), reason="bestätigt", now=NOW)
    assert refused.value.code == "ASSIST-BREAKGLASS-SECOND"
    with pytest.raises(DelegationError):
        bg.confirm(a.id, "dora", BREAKGLASS, reason=" ", now=NOW)
    assert a.confirmed_by is None


@pytest.mark.req("SE-41")
def test_a_confirmed_emergency_access_is_not_confirmed_again() -> None:
    chain = Chain()
    bg = BreakGlass(chain, catalog=OFF["off"])
    a = bg.activate("dora", BREAKGLASS, owner="anna", reason="Verdacht", minutes=60, now=NOW)
    bg.confirm(a.id, "gerd", BREAKGLASS, reason="bestätigt", now=NOW)
    with pytest.raises(DelegationError) as refused:
        bg.confirm(a.id, "dora", BREAKGLASS, reason="noch einmal", now=NOW)
    assert refused.value.code == "ASSIST-BREAKGLASS-SECOND"
    assert a.confirmed_by == "gerd"
    assert _entry(chain, "breakglass.confirmed")["activation"] == a.id


@pytest.mark.req("SE-05")
def test_with_four_eyes_off_only_the_responsible_person_requests_a_role() -> None:
    grants = RoleGrants(Chain(), {ROLE: "dora"}, catalog=OFF["off"])
    with pytest.raises(IdentityError) as refused:
        grants.request("empfang", ROLE, by="erik")
    assert refused.value.code == "ASSIST-IDENTITY-NOT-OWNER"


def test_no_approval_keeps_a_hard_coded_same_person_check() -> None:
    """ADR 0071: the person rule of an approval goes through `app.core.four_eyes`."""
    paths = [
        "src/app/core/mandate.py",
        "src/app/core/company.py",
        "src/app/core/review.py",
        "src/app/core/delegation.py",
        "src/app/auth/service_identity.py",
    ]
    for path in paths:
        text = (ROOT / path).read_text(encoding="utf-8")
        assert "four_eyes.person_rule(" in text, path
    migration = ROOT / "src/app/db/migrations/0042_mandate_self_approval.sql"
    assert "DROP CONSTRAINT" in migration.read_text(encoding="utf-8")
