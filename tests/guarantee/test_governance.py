"""Governance chain, emergency stop, names and start profiles (SE-52, FA-73, FA-78, FA-79)."""

from __future__ import annotations

import dataclasses

import pytest

from app.core.governance import Chain, ChainError
from app.core.names import AssistantNameError, NameRegistry
from app.core.profiles import START_PROFILES, apply_profile
from app.core.stops import SCOPES, StopRegistry, StopTarget


@pytest.mark.req("SE-52")
def test_chain_links_every_entry_to_its_predecessor() -> None:
    c = Chain()
    a = c.append("mandate.approved", actor="dora", subject="mira", facts={"digest": "sha256:1"})
    b = c.append("grant.created", actor="anna", subject="anna", facts={"target": "imap"})
    assert b.prev == a.hash
    c.verify()


@pytest.mark.req("SE-52")
@pytest.mark.parametrize("field", ["kind", "actor", "subject", "facts"])
@pytest.mark.sector("E-13", "N-18")
def test_tampering_is_detected(field: str) -> None:
    c = Chain()
    c.append("mandate.approved", actor="dora", subject="mira", facts={"digest": "sha256:1"})
    c.append("stop.set", actor="erik", subject="installation", facts={})
    first = c.entries[0]
    new: dict[str, object] = {
        "kind": "x",
        "actor": "mallory",
        "subject": "other",
        "facts": {"digest": "sha256:2"},
    }
    c.entries[0] = dataclasses.replace(first, **{field: new[field]})  # type: ignore[arg-type]
    with pytest.raises(ChainError):
        c.verify()


@pytest.mark.req("SE-52")
@pytest.mark.sector("N-18")
def test_entries_hold_no_payload() -> None:
    c = Chain()
    with pytest.raises(ChainError, match="payload"):
        c.append(
            "access",
            actor="assist:mira",
            subject="anna",
            facts={"body": "Sehr geehrte Damen und Herren ..."},
        )


@pytest.mark.req("SE-52")
@pytest.mark.sector("H-12")
def test_export_is_pseudonymised() -> None:
    c = Chain()
    c.append("grant.created", actor="anna", subject="anna", facts={"target": "imap"})
    out = c.export(pseudonym_key=b"k" * 32)
    assert "anna" not in str(out)
    again = Chain()
    again.append("grant.created", actor="anna", subject="anna", facts={"target": "imap"})
    assert again.export(pseudonym_key=b"k" * 32)[0]["actor"] == out[0]["actor"]


@pytest.mark.req("FA-73")
@pytest.mark.sector("G-22")
def test_stop_scopes() -> None:
    assert SCOPES == ("installation", "channel", "assistant", "action", "grant", "person")


@pytest.mark.req("FA-73")
@pytest.mark.parametrize(
    ("scope", "value", "hit"),
    [
        ("installation", "*", True),
        ("channel", "zulip", True),
        ("channel", "matrix", False),
        ("assistant", "mira", True),
        ("assistant", "otto", False),
        ("action", "mail.draft", True),
        ("action", "wiki.edit", False),
        ("grant", "g-1", True),
        ("person", "anna", True),
        ("person", "ben", False),
    ],
)
def test_stop_applies_to_matching_targets(scope: str, value: str, hit: bool) -> None:
    chain = Chain()
    stops = StopRegistry(chain)
    stops.set(scope, value, by="erik")
    target = StopTarget(
        channel="zulip", assistant="mira", action="mail.draft", grant="g-1", person="anna"
    )
    assert bool(stops.active_for(target)) is hit
    assert chain.entries[-1].kind == "stop.set"


@pytest.mark.req("FA-73")
def test_a_person_stop_does_not_hold_a_target_without_a_person() -> None:
    stops = StopRegistry(Chain())
    stops.set("person", "anna", by="anna")
    assert not stops.active_for(StopTarget(channel="web", assistant="mira", action="x"))


@pytest.mark.req("FA-73")
@pytest.mark.sector("N-21")
def test_lifting_a_stop_is_journalled() -> None:
    chain = Chain()
    stops = StopRegistry(chain)
    stops.set("assistant", "mira", by="erik")
    stops.lift("assistant", "mira", by="erik")
    target = StopTarget(channel="zulip", assistant="mira", action="mail.draft", grant="g-1")
    assert not stops.active_for(target)
    assert [e.kind for e in chain.entries] == ["stop.set", "stop.lifted"]


@pytest.mark.req("FA-79")
def test_reserved_names_are_rejected_for_personal_assistants() -> None:
    reg = NameRegistry()
    reg.reserve("Empfang", by="erik")
    with pytest.raises(AssistantNameError):
        reg.name_personal("anna", "empfang")
    reg.name_personal("anna", "Mira")
    reg.name_personal("ben", "Mira")
    assert reg.resolve("Mira", caller="anna") == "personal:anna"
    assert reg.resolve("Mira", caller="ben") == "personal:ben"
    assert reg.resolve("Empfang", caller="anna") == "function:empfang"


@pytest.mark.req("FA-78")
def test_start_profiles_set_all_personal_settings() -> None:
    assert set(START_PROFILES) == {"reserved", "balanced", "proactive"}
    keys = {frozenset(p) for p in START_PROFILES.values()}
    assert len(keys) == 1
    s = apply_profile("reserved")
    assert s["learning_mode"] == "ask"
    assert s["group_mode"] == "addressed_only"
