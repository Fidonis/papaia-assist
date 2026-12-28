"""Company profile in every mandate (FA-44) and mandate templates (FA-72)."""

from __future__ import annotations

import pytest

from app.core.company import ProfileError, ProfileStore, run_context
from app.core.governance import Chain
from app.core.levels import default_ceilings
from app.core.mandate import MandateStore, load_mandate
from app.core.templates import TEMPLATES, render

PROFILE = """
apiVersion: assist.papaia/v1
kind: CompanyProfile
metadata: {name: musterbau}
spec:
  company: Musterbau GmbH
  hours: Mo-Fr 8-17 Uhr
  holidays: ["2026-12-24"]
  glossary: {LV: Leistungsverzeichnis}
"""


def mandate_text() -> str:
    return render(
        "personal",
        name="mira",
        person="anna",
        display="Mira",
        display_person="Anna",
        profile="musterbau",
    )


def stores() -> tuple[MandateStore, ProfileStore]:
    chain = Chain()
    m, p = MandateStore(chain=chain), ProfileStore(chain=chain)
    v = m.propose(mandate_text(), author="anna", ceilings=default_ceilings())
    m.approve("mira", v, approver="dora")
    return m, p


@pytest.mark.req("FA-44")
def test_no_run_without_an_approved_profile() -> None:
    m, p = stores()
    p.propose(PROFILE, author="dora")
    with pytest.raises(ProfileError):
        run_context(m, p, "mira")


@pytest.mark.req("FA-44")
def test_profile_change_appears_in_the_next_run_after_approval() -> None:
    m, p = stores()
    p.approve("musterbau", p.propose(PROFILE, author="dora"), approver="erik")
    assert run_context(m, p, "mira").profile["hours"] == "Mo-Fr 8-17 Uhr"
    changed = PROFILE.replace("Mo-Fr 8-17 Uhr", "Mo-Do 7-16 Uhr, Fr 7-12 Uhr")
    v2 = p.propose(changed, author="dora")
    assert run_context(m, p, "mira").profile["hours"] == "Mo-Fr 8-17 Uhr"
    p.approve("musterbau", v2, approver="erik")
    ctx = run_context(m, p, "mira")
    assert ctx.profile["hours"] == "Mo-Do 7-16 Uhr, Fr 7-12 Uhr"
    assert ctx.profile_digest == v2


@pytest.mark.req("FA-44")
def test_mandate_without_profile_is_invalid() -> None:
    text = mandate_text().replace("  companyProfile: musterbau\n", "")
    with pytest.raises(Exception, match="companyProfile"):
        load_mandate(text, ceilings=default_ceilings())


@pytest.mark.req("FA-72")
@pytest.mark.parametrize("template", TEMPLATES)
def test_every_template_yields_a_valid_mandate(template: str) -> None:
    text = render(
        template,
        name="x1",
        person="anna",
        function="einkauf",
        team="vertrieb",
        display="Assistenz",
        display_person="Anna",
        profile="musterbau",
    )
    m = load_mandate(text, ceilings=default_ceilings())
    assert m["spec"]["disclosure"] is True
    assert m["spec"]["companyProfile"] == "musterbau"
