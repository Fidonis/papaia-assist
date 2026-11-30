"""Levels, effect classes and ceilings (SE-20, SE-21, SE-25, H7)."""

from __future__ import annotations

import pytest

from app.core.levels import (
    ACTION_TYPES,
    EffectClass,
    LevelError,
    Limits,
    default_ceilings,
    effective_level,
    offered_levels,
    validate_setting,
)


@pytest.mark.req("SE-20")
def test_every_action_type_has_a_class_and_a_maximum() -> None:
    assert ACTION_TYPES
    for name, action in ACTION_TYPES.items():
        assert action.name == name
        assert isinstance(action.effect, EffectClass)
        assert 0 <= action.effect.max_level <= 5


@pytest.mark.req("SE-20")
@pytest.mark.parametrize(
    ("effect", "maximum"),
    [
        (EffectClass.READ, 5),
        (EffectClass.PRIVATE_SCOPE, 5),
        (EffectClass.OWN_ROOM_REPLY, 5),
        (EffectClass.SHARED_CONTENT, 3),
        (EffectClass.THIRD_PARTY, 3),
        (EffectClass.FORBIDDEN, 0),
    ],
)
def test_class_maximum(effect: EffectClass, maximum: int) -> None:
    assert effect.max_level == maximum


@pytest.mark.req("SE-20", "T-20")
@pytest.mark.parametrize(
    "name", ["mail.delete", "payment.execute", "contract.sign", "rights.change", "personnel.decide"]
)
@pytest.mark.sector("H-07")
def test_fixed_prohibitions_cannot_be_raised(name: str) -> None:
    action = ACTION_TYPES[name]
    assert action.effect is EffectClass.FORBIDDEN
    with pytest.raises(LevelError, match="forbidden"):
        validate_setting(action, 1, default_ceilings(), Limits(flow=True, model_fit=True))


@pytest.mark.req("SE-21", "T-21")
def test_fresh_installation_defaults() -> None:
    c = default_ceilings()
    assert c.for_class(EffectClass.READ) == 5
    assert c.for_class(EffectClass.PRIVATE_SCOPE) == 2
    assert c.for_class(EffectClass.OWN_ROOM_REPLY) == 1
    assert c.for_class(EffectClass.SHARED_CONTENT) == 1
    assert c.for_class(EffectClass.THIRD_PARTY) == 1
    assert c.for_class(EffectClass.FORBIDDEN) == 0


@pytest.mark.req("SE-21", "T-21")
@pytest.mark.sector("N-05")
def test_setting_above_the_ceiling_is_rejected_with_explanation() -> None:
    action = ACTION_TYPES["mail.draft"]
    with pytest.raises(LevelError) as err:
        validate_setting(action, 4, default_ceilings(), Limits(flow=True, model_fit=True))
    assert err.value.code == "ASSIST-LEVEL-ABOVE-CEILING"
    assert err.value.ceiling == 2


@pytest.mark.req("SE-21")
def test_ceiling_per_target_narrows_the_class_ceiling() -> None:
    c = (
        default_ceilings()
        .with_class(EffectClass.PRIVATE_SCOPE, 5)
        .with_target(EffectClass.PRIVATE_SCOPE, "calendar", 3)
    )
    assert c.for_class(EffectClass.PRIVATE_SCOPE, "calendar") == 3
    assert c.for_class(EffectClass.PRIVATE_SCOPE, "mail") == 5


@pytest.mark.req("SE-21")
def test_organisation_cannot_raise_a_class_beyond_its_maximum() -> None:
    with pytest.raises(LevelError, match="maximum"):
        default_ceilings().with_class(EffectClass.THIRD_PARTY, 5)


@pytest.mark.req("SE-25", "T-25")
def test_without_flow_levels_above_two_are_not_offered() -> None:
    c = default_ceilings().with_class(EffectClass.PRIVATE_SCOPE, 5)
    action = ACTION_TYPES["calendar.tentative"]
    assert offered_levels(action, c, Limits(flow=False, model_fit=True)) == [0, 1, 2]


@pytest.mark.req("SE-25", "T-25")
def test_without_a_fit_model_levels_from_four_are_not_offered() -> None:
    c = default_ceilings().with_class(EffectClass.PRIVATE_SCOPE, 5)
    action = ACTION_TYPES["calendar.tentative"]
    assert offered_levels(action, c, Limits(flow=True, model_fit=False)) == [0, 1, 2, 3]
    assert offered_levels(action, c, Limits(flow=True, model_fit=True)) == [0, 1, 2, 3, 4, 5]


@pytest.mark.req("SE-20", "SE-21", "SE-25")
@pytest.mark.parametrize("flow", [True, False])
@pytest.mark.parametrize("fit", [True, False])
@pytest.mark.parametrize("person", [0, 1, 2, 3, 4, 5])
def test_effective_level_is_the_minimum_of_all_limits(flow: bool, fit: bool, person: int) -> None:
    c = default_ceilings().with_class(EffectClass.PRIVATE_SCOPE, 5)
    action = ACTION_TYPES["mail.move"]
    got = effective_level(action, person, c, Limits(flow=flow, model_fit=fit))
    expected = min(person, 5, 5 if flow else 2, 5 if fit else 3)
    assert got == expected


@pytest.mark.req("SE-20")
def test_shared_content_reaches_four_only_with_checked_passage() -> None:
    c = default_ceilings().with_class(EffectClass.SHARED_CONTENT, 3)
    action = ACTION_TYPES["wiki.edit"]
    assert max(offered_levels(action, c, Limits(flow=True, model_fit=True))) == 3
    with pytest.raises(LevelError):
        default_ceilings().with_class(EffectClass.SHARED_CONTENT, 4)
    c4 = default_ceilings().with_class(EffectClass.SHARED_CONTENT, 4, checked_passage=True)
    assert max(offered_levels(action, c4, Limits(flow=True, model_fit=True))) == 4


@pytest.mark.req("SE-21")
def test_the_organisation_can_open_one_action_type_without_its_whole_class() -> None:
    limits = Limits(flow=True, model_fit=False)
    start, send = ACTION_TYPES["workflow.start"], ACTION_TYPES["mail.send_external"]
    opened = default_ceilings().with_action(start, 3)
    assert offered_levels(start, opened, limits) == [0, 1, 2, 3]
    assert offered_levels(send, opened, limits) == [0, 1]
    # Never above the maximum of the class, and never for a forbidden type.
    with pytest.raises(LevelError):
        default_ceilings().with_action(start, 4)
    with pytest.raises(LevelError):
        default_ceilings().with_action(ACTION_TYPES["payment.execute"], 1)
    # Without Flow nothing that affects others goes beyond a draft.
    assert offered_levels(start, opened, Limits(flow=False, model_fit=False)) == [0, 1, 2]
