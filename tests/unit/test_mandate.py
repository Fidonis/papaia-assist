"""Mandate as a versioned YAML file with schema, digest and approval (FA-71, AR-05)."""

from __future__ import annotations

import pytest

from app.core.governance import Chain
from app.core.levels import EffectClass, default_ceilings
from app.core.mandate import (
    MandateError,
    MandateStore,
    digest,
    load_mandate,
    tool_hash,
)

YAML = """
apiVersion: assist.papaia/v1
kind: Mandate
metadata:
  name: mira
  principal: person:anna
  responsible: anna
spec:
  displayName: Mira
  disclosure: true
  instruction: Du unterstützt Anna im Vertrieb.
  companyProfile: musterbau
  sources: [wiki:vertrieb, docs:angebote]
  channels: [web, zulip]
  roles: [user, project-x]
  levels:
    mail.draft: 2
    calendar.tentative: 2
  tools:
    - name: knowledge.find
      schema: {type: object, properties: {need: {type: string}}, required: [need]}
"""


def loaded(text: str = YAML) -> dict[str, object]:
    return load_mandate(text, ceilings=default_ceilings())


@pytest.mark.req("FA-71")
def test_valid_mandate_loads() -> None:
    m = loaded()
    assert m["metadata"] == {"name": "mira", "principal": "person:anna", "responsible": "anna"}


@pytest.mark.req("FA-71")
def test_digest_is_stable_and_order_independent() -> None:
    a = loaded()
    b = loaded(
        YAML.replace("  sources: [wiki:vertrieb, docs:angebote]\n", "").replace(
            "  channels: [web, zulip]\n",
            "  channels: [web, zulip]\n  sources: [wiki:vertrieb, docs:angebote]\n",
        )
    )
    assert digest(a) == digest(b)
    assert digest(a).startswith("sha256:")


@pytest.mark.req("FA-71")
@pytest.mark.parametrize(
    ("change", "code"),
    [
        (("  disclosure: true", "  disclosure: false"), "ASSIST-MANDATE-DISCLOSURE"),
        (("  responsible: anna", '  responsible: ""'), "ASSIST-MANDATE-SCHEMA"),
        (("kind: Mandate", "kind: Other"), "ASSIST-MANDATE-SCHEMA"),
        (("    mail.draft: 2", "    mail.draft: 4"), "ASSIST-LEVEL-ABOVE-CEILING"),
        (("    mail.draft: 2", "    mail.delete: 1"), "ASSIST-LEVEL-FORBIDDEN"),
        (("    mail.draft: 2", "    unknown.thing: 1"), "ASSIST-MANDATE-UNKNOWN-ACTION"),
        (
            ("  instruction: Du", "  instructionFile: https://x.example/i.txt\n  instruction: Du"),
            "ASSIST-MANDATE-SCHEMA",
        ),
    ],
)
def test_invalid_mandates_are_rejected(change: tuple[str, str], code: str) -> None:
    with pytest.raises(MandateError) as err:
        loaded(YAML.replace(*change))
    assert err.value.code == code


@pytest.mark.req("FA-05", "DS-01")
def test_disclosure_cannot_be_switched_off() -> None:
    with pytest.raises(MandateError) as err:
        loaded(YAML.replace("  disclosure: true\n", ""))
    assert err.value.code in ("ASSIST-MANDATE-SCHEMA", "ASSIST-MANDATE-DISCLOSURE")


@pytest.mark.req("FA-71")
def test_change_without_approval_does_not_take_effect() -> None:
    store = MandateStore(chain=Chain())
    v1 = store.propose(YAML, author="erik", ceilings=default_ceilings())
    assert store.effective("mira") is None
    store.approve("mira", v1, approver="dora")
    assert store.effective("mira") == v1
    v2 = store.propose(
        YAML.replace("Vertrieb.", "Vertrieb und Einkauf."),
        author="erik",
        ceilings=default_ceilings(),
    )
    assert v2 != v1
    assert store.effective("mira") == v1
    store.approve("mira", v2, approver="dora")
    assert store.effective("mira") == v2


@pytest.mark.req("FA-71")
@pytest.mark.sector("E-17")
def test_author_cannot_approve_own_change() -> None:
    store = MandateStore(chain=Chain())
    v1 = store.propose(YAML, author="erik", ceilings=default_ceilings())
    with pytest.raises(MandateError) as err:
        store.approve("mira", v1, approver="erik")
    assert err.value.code == "ASSIST-MANDATE-SELF-APPROVAL"


@pytest.mark.req("FA-71")
def test_approval_is_bound_to_the_digest() -> None:
    store = MandateStore(chain=Chain())
    store.propose(YAML, author="erik", ceilings=default_ceilings())
    with pytest.raises(MandateError) as err:
        store.approve("mira", "sha256:" + "0" * 64, approver="dora")
    assert err.value.code == "ASSIST-MANDATE-UNKNOWN-VERSION"


@pytest.mark.req("AR-05")
def test_changed_tool_schema_blocks_the_tool() -> None:
    store = MandateStore(chain=Chain())
    v1 = store.propose(YAML, author="erik", ceilings=default_ceilings())
    store.approve("mira", v1, approver="dora")
    approved = {"type": "object", "properties": {"need": {"type": "string"}}, "required": ["need"]}
    changed = {
        "type": "object",
        "properties": {"need": {"type": "string"}, "to": {"type": "string"}},
    }
    assert store.tool_allowed("mira", "knowledge.find", tool_hash(approved))
    assert not store.tool_allowed("mira", "knowledge.find", tool_hash(changed))
    assert not store.tool_allowed("mira", "mail.send", tool_hash(approved))


@pytest.mark.req("SE-21")
def test_ceiling_change_makes_a_stored_mandate_invalid_on_next_load() -> None:
    lowered = default_ceilings().with_class(EffectClass.PRIVATE_SCOPE, 1)
    with pytest.raises(MandateError) as err:
        load_mandate(YAML, ceilings=lowered)
    assert err.value.code == "ASSIST-LEVEL-ABOVE-CEILING"
