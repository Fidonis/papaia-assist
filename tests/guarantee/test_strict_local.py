"""Mandate template "strictly local" (DS-10)."""

from __future__ import annotations

import pytest

from app.core.content import DataClass
from app.core.levels import default_ceilings
from app.core.mandate import MandateError, load_mandate, strict_local
from app.core.templates import render
from app.models.policy import ModelPolicy, ModelRoute, PolicyError, for_mandate

VALUES = {
    "name": "kanzlei-anna",
    "person": "anna",
    "display": "Vera",
    "display_person": "Anna",
    "profile": "kanzlei",
}
POLICY = ModelPolicy(
    [
        ModelRoute("local-medium", local=True, fit=True),
        ModelRoute("hosted-large", local=False, fit=True, max_class=DataClass.RESTRICTED),
    ]
)


@pytest.mark.req("DS-10")
def test_template_is_strictly_local_and_loads() -> None:
    m = load_mandate(render("strict-local", **VALUES), ceilings=default_ceilings())
    assert strict_local(m)
    policy = for_mandate(POLICY, strict_local=True)
    assert [r.name for r in policy.allowed(DataClass.PUBLIC)] == ["local-medium"]
    with pytest.raises(PolicyError):
        policy.choose(DataClass.PUBLIC, prefer="hosted-large")


@pytest.mark.req("DS-10")
@pytest.mark.parametrize("channels", ["[web, teams]", "[slack]"])
def test_third_party_channel_cannot_be_switched_on(channels: str) -> None:
    t = render("strict-local", **VALUES).replace("channels: [web]", f"channels: {channels}")
    with pytest.raises(MandateError) as err:
        load_mandate(t, ceilings=default_ceilings())
    assert err.value.code == "ASSIST-MANDATE-STRICT-LOCAL"


@pytest.mark.req("DS-10")
def test_no_sending_without_approval() -> None:
    t = render("strict-local", **VALUES).replace(
        "    calendar.tentative: 1", "    calendar.tentative: 1\n    mail.send_internal: 4"
    )
    with pytest.raises(MandateError) as err:
        load_mandate(t, ceilings=default_ceilings())
    assert err.value.code in ("ASSIST-MANDATE-STRICT-LOCAL", "ASSIST-LEVEL-CEILING")


@pytest.mark.req("DS-10")
def test_strictness_cannot_be_dropped_silently() -> None:
    m = load_mandate(render("personal", **VALUES), ceilings=default_ceilings())
    assert not strict_local(m)
