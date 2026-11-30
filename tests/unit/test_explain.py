"""The assistant names the setting behind what it did or left undone (FA-78)."""

from __future__ import annotations

import dataclasses

import pytest

from app.core.explain import explain
from app.core.gate import GateFacts, Session, decide
from app.core.levels import ACTION_TYPES, EffectClass, Limits, default_ceilings
from app.core.trust import Trust


def facts(**over: object) -> GateFacts:
    base = GateFacts(
        action=ACTION_TYPES["mail.draft"],
        target="mail",
        person_level=2,
        ceilings=default_ceilings().with_class(EffectClass.PRIVATE_SCOPE, 5),
        limits=Limits(flow=True, model_fit=True),
        trust=Trust.HIGH,
        explicit_instruction=False,
        in_mandate=True,
        tool_schema_ok=True,
        stopped=frozenset(),
        sources_in_room_profile=True,
        data_class_ok=True,
        recipients_ok=True,
        rate_ok=True,
        session=Session(foreign_content=False, private_data=False),
    )
    return dataclasses.replace(base, **over)  # type: ignore[arg-type]


@pytest.mark.req("FA-78")
def test_why_did_you_not_ask_names_the_personal_level() -> None:
    f = facts(person_level=5)
    e = explain(decide(f), f)
    assert e.setting == "level:mail.draft"
    assert e.code == "ASSIST-EXPLAIN-PERSONAL-LEVEL"
    assert e.values == {"action": "mail.draft", "level": "5"}


@pytest.mark.req("FA-78")
def test_ceiling_is_named_when_it_limited_the_level() -> None:
    f = facts(person_level=5, ceilings=default_ceilings())
    e = explain(decide(f), f)
    assert e.setting == "ceiling:private_scope"
    assert e.code == "ASSIST-EXPLAIN-CEILING"


@pytest.mark.req("FA-78")
def test_channel_trust_is_named() -> None:
    f = facts(person_level=5, trust=Trust.LOW)
    e = explain(decide(f), f)
    assert e.setting == "trust:channel"


@pytest.mark.req("FA-78")
def test_two_of_three_is_named() -> None:
    ceilings = default_ceilings().with_class(EffectClass.SHARED_CONTENT, 4, checked_passage=True)
    f = facts(
        action=ACTION_TYPES["wiki.edit"],
        person_level=4,
        ceilings=ceilings,
        session=Session(foreign_content=True, private_data=True),
    )
    e = explain(decide(f), f)
    assert e.setting == "rule:two_of_three"
    same_without_rule = facts(
        action=ACTION_TYPES["wiki.edit"],
        person_level=3,
        ceilings=ceilings,
        session=Session(foreign_content=True, private_data=True),
    )
    assert explain(decide(same_without_rule), same_without_rule).setting == "level:wiki.edit"


@pytest.mark.req("FA-78")
def test_denial_names_its_reason() -> None:
    f = facts(stopped=frozenset({"assistant"}))
    e = explain(decide(f), f)
    assert e.setting == "stop"
    assert e.code == "ASSIST-GATE-STOPPED"
