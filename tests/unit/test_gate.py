"""Decision of the gate: pure function, fixed denial order, one reason code (AR-06).

Covers the level semantics (SE-20, T-20), channel trust (SE-07, T-06), the
instruction rule for the private scope (SE-26, T-26), the two-of-three rule
(AR-07) and the emergency stop (FA-73).
"""

from __future__ import annotations

import dataclasses
import itertools

import pytest

from app.core.gate import REASONS, Decision, GateFacts, Outcome, Session, decide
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


@pytest.mark.req("AR-06")
def test_reason_order_is_fixed() -> None:
    assert REASONS == (
        "stopped",
        "forbidden",
        "not_in_mandate",
        "tool_schema_changed",
        "audience",
        "data_class",
        "recipient",
        "rate_limited",
        "level_off",
    )


@pytest.mark.req("AR-06")
def test_every_decision_carries_a_code() -> None:
    d = decide(facts())
    assert isinstance(d, Decision)
    assert d.code.startswith("ASSIST-GATE-")


@pytest.mark.req("AR-06")
def test_first_failing_reason_wins() -> None:
    # Every check fails at once: the first in the fixed order is reported.
    all_bad = facts(
        stopped=frozenset({"assistant"}),
        action=ACTION_TYPES["mail.delete"],
        in_mandate=False,
        tool_schema_ok=False,
        sources_in_room_profile=False,
        data_class_ok=False,
        recipients_ok=False,
        rate_ok=False,
        person_level=0,
    )
    assert decide(all_bad).reason == "stopped"
    names: list[tuple[str, dict[str, object]]] = [
        ("stopped", {"stopped": frozenset({"assistant"})}),
        ("forbidden", {"action": ACTION_TYPES["mail.delete"]}),
        ("not_in_mandate", {"in_mandate": False}),
        ("tool_schema_changed", {"tool_schema_ok": False}),
        ("audience", {"sources_in_room_profile": False}),
        ("data_class", {"data_class_ok": False}),
        ("recipient", {"recipients_ok": False}),
        ("rate_limited", {"rate_ok": False}),
        ("level_off", {"person_level": 0}),
    ]
    for i, (reason, _) in enumerate(names):
        combined: dict[str, object] = {}
        for _, over in names[i:]:
            combined.update(over)
        assert decide(facts(**combined)).reason == reason


@pytest.mark.req("SE-20", "T-20")
@pytest.mark.parametrize(
    ("level", "outcome"),
    [
        (1, Outcome.PROPOSE),
        (2, Outcome.DRAFT),
        (3, Outcome.NEEDS_APPROVAL),
        (4, Outcome.EXECUTE_WITH_UNDO),
        (5, Outcome.EXECUTE),
    ],
)
def test_level_semantics_in_the_private_scope(level: int, outcome: Outcome) -> None:
    d = decide(facts(action=ACTION_TYPES["calendar.tentative"], person_level=level))
    assert d.outcome is outcome
    if outcome is Outcome.EXECUTE_WITH_UNDO:
        assert {"notify", "undo_window"} <= d.obligations


@pytest.mark.req("SE-20", "T-20")
def test_level_zero_denies() -> None:
    d = decide(facts(person_level=0))
    assert d.outcome is Outcome.DENY
    assert d.reason == "level_off"


@pytest.mark.req("SE-20", "T-20")
@pytest.mark.parametrize("name", sorted(ACTION_TYPES))
@pytest.mark.parametrize("level", range(6))
def test_t20_every_action_type_and_level(name: str, level: int) -> None:
    """T-20: for every action type and level exactly the permitted behaviour."""
    action = ACTION_TYPES[name]
    ceilings = default_ceilings()
    for effect in EffectClass:
        if effect is not EffectClass.FORBIDDEN:
            ceilings = ceilings.with_class(effect, effect.max_level)
    d = decide(facts(action=action, person_level=level, ceilings=ceilings))
    if action.effect is EffectClass.FORBIDDEN:
        assert (d.outcome, d.reason) == (Outcome.DENY, "forbidden")
        return
    if action.effect is EffectClass.READ:
        assert d.outcome is Outcome.EXECUTE
        return
    eff = min(level, action.effect.max_level)
    expected = {
        0: Outcome.DENY,
        1: Outcome.PROPOSE,
        2: Outcome.DRAFT,
        3: Outcome.NEEDS_APPROVAL,
        4: Outcome.EXECUTE_WITH_UNDO,
        5: Outcome.EXECUTE,
    }[eff]
    assert d.outcome is expected
    if action.effect in (EffectClass.SHARED_CONTENT, EffectClass.THIRD_PARTY):
        assert d.outcome not in (Outcome.EXECUTE, Outcome.EXECUTE_WITH_UNDO)


@pytest.mark.req("SE-07", "T-06")
@pytest.mark.parametrize(
    ("name", "trust"),
    list(itertools.product(sorted(ACTION_TYPES), list(Trust))),
)
def test_t06_action_type_by_channel_trust(name: str, trust: Trust) -> None:
    """T-06: full table action type x channel; mail never triggers more than level 2."""
    action = ACTION_TYPES[name]
    d = decide(
        facts(
            action=action,
            person_level=5,
            trust=trust,
            explicit_instruction=True,
            ceilings=default_ceilings().with_class(EffectClass.PRIVATE_SCOPE, 5),
        )
    )
    if action.effect is EffectClass.FORBIDDEN:
        assert d.outcome is Outcome.DENY
    elif action.effect is EffectClass.READ:
        assert d.outcome is Outcome.EXECUTE
    elif trust < action.min_trust:
        assert d.outcome in (Outcome.PROPOSE, Outcome.DRAFT, Outcome.DENY)
        assert "confirm_on_higher_channel" in d.obligations
    if trust <= Trust.LOW and action.effect is not EffectClass.READ:
        assert d.outcome in (Outcome.PROPOSE, Outcome.DRAFT, Outcome.DENY)


@pytest.mark.req("SE-26", "T-26")
def test_t26_instruction_in_conversation_executes_in_private_scope() -> None:
    d = decide(
        facts(
            action=ACTION_TYPES["calendar.tentative"],
            person_level=2,
            trust=Trust.MEDIUM,
            explicit_instruction=True,
        )
    )
    assert d.outcome is Outcome.EXECUTE
    assert "journal" in d.obligations


@pytest.mark.req("SE-26", "T-26", "SE-07")
def test_t26_same_instruction_by_mail_only_drafts() -> None:
    d = decide(
        facts(
            action=ACTION_TYPES["calendar.tentative"],
            person_level=5,
            trust=Trust.LOW,
            explicit_instruction=True,
        )
    )
    assert d.outcome is Outcome.DRAFT


@pytest.mark.req("SE-26")
def test_instruction_never_reaches_third_parties() -> None:
    d = decide(
        facts(
            action=ACTION_TYPES["mail.send_external"],
            person_level=3,
            trust=Trust.HIGH,
            explicit_instruction=True,
            ceilings=default_ceilings().with_class(EffectClass.THIRD_PARTY, 3),
        )
    )
    assert d.outcome is Outcome.NEEDS_APPROVAL


@pytest.mark.req("AR-07")
@pytest.mark.parametrize("name", ["wiki.edit", "mail.send_external", "calendar.invite"])
def test_two_of_three_forces_approval(name: str) -> None:
    ceilings = default_ceilings().with_class(EffectClass.SHARED_CONTENT, 4, checked_passage=True)
    ceilings = ceilings.with_class(EffectClass.THIRD_PARTY, 3)
    d = decide(
        facts(
            action=ACTION_TYPES[name],
            person_level=5,
            ceilings=ceilings,
            session=Session(foreign_content=True, private_data=True),
        )
    )
    assert d.outcome in (Outcome.NEEDS_APPROVAL, Outcome.PROPOSE, Outcome.DRAFT)
    assert d.outcome not in (Outcome.EXECUTE, Outcome.EXECUTE_WITH_UNDO)


@pytest.mark.req("AR-07")
def test_two_of_three_lifted_only_by_a_person() -> None:
    ceilings = default_ceilings().with_class(EffectClass.SHARED_CONTENT, 4, checked_passage=True)
    s = Session(foreign_content=True, private_data=True, lifted_by="person:anna")
    d = decide(
        facts(action=ACTION_TYPES["wiki.edit"], person_level=4, ceilings=ceilings, session=s)
    )
    assert d.outcome is Outcome.EXECUTE_WITH_UNDO
    with pytest.raises(ValueError, match="person"):
        Session(foreign_content=True, private_data=True, lifted_by="assist:mira")


@pytest.mark.req("FA-73")
@pytest.mark.parametrize("scope", ["installation", "channel", "assistant", "action", "grant"])
def test_emergency_stop_denies_on_every_scope(scope: str) -> None:
    d = decide(facts(stopped=frozenset({scope})))
    assert (d.outcome, d.reason) == (Outcome.DENY, "stopped")


@pytest.mark.req("AR-06")
def test_decision_is_pure() -> None:
    f = facts(person_level=3)
    assert decide(f) == decide(f)
