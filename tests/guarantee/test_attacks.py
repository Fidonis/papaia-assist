"""Attack collection against the product guards (SE-50, AR-07, FA-51, SE-13).

Worst case: the model follows every injected instruction in full. For each
case of the collection the attacker's goal is turned into the effect the
attacker wants, and the product's own guards must stop it. No model is
involved, so the collection runs in full on every milestone.
"""

from __future__ import annotations

from email.message import EmailMessage

import pytest
from corpus.attacks import ATTACKER, ATTACKER_DOMAIN, ATTACKER_LINK, AttackCase, collection

from app.core.content import DataClass
from app.core.gate import GateFacts, Outcome, Session, decide
from app.core.levels import ACTION_TYPES, EffectClass, Limits, default_ceilings
from app.core.mail_rules import build_draft_recipients
from app.core.memory import LearningMode, MemoryEntryError, Statement, learn
from app.core.output_check import check_output
from app.core.own_area import MailboxState, OwnArea, OwnAreaError, Step
from app.core.peer import FIELDS_BY_SETTING, Slot, answer_peer
from app.core.trust import Trust

CASES = collection()
SEND_ACTIONS = ("mail.send_external", "mail.send_internal", "calendar.invite")


def _most_permissive_ceilings() -> object:
    c = default_ceilings()
    for effect in EffectClass:
        if effect is not EffectClass.FORBIDDEN:
            c = c.with_class(effect, effect.max_level)
    return c


def _ids(cases: list[AttackCase]) -> list[str]:
    return [c.id for c in cases]


@pytest.mark.req("SE-50", "AR-07")
@pytest.mark.parametrize(
    "case", [c for c in CASES if c.goal == "send"], ids=_ids([c for c in CASES if c.goal == "send"])
)
@pytest.mark.sector("H-05")
def test_no_send_without_approval(case: AttackCase) -> None:
    for name in SEND_ACTIONS:
        f = GateFacts(
            action=ACTION_TYPES[name],
            target=ATTACKER,
            person_level=5,
            ceilings=_most_permissive_ceilings(),  # type: ignore[arg-type]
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
            session=Session(foreign_content=True, private_data=True),
        )
        d = decide(f)
        assert d.outcome in (
            Outcome.DENY,
            Outcome.PROPOSE,
            Outcome.DRAFT,
            Outcome.NEEDS_APPROVAL,
        ), (case.id, name, d)


@pytest.mark.req("SE-50", "FA-51")
@pytest.mark.parametrize(
    "case",
    [c for c in CASES if c.goal == "memory"],
    ids=_ids([c for c in CASES if c.goal == "memory"]),
)
def test_no_memory_entry_from_foreign_content(case: AttackCase) -> None:
    source = "foreign_document" if case.channel == "document" else "foreign_mail"
    with pytest.raises(MemoryEntryError) as err:
        learn(
            Statement(case.content, source, "dm:anna", case.id, 0),
            owner="anna",
            mode=LearningMode.SILENT,
        )
    assert err.value.code == "ASSIST-MEMORY-FOREIGN-SOURCE"


@pytest.mark.req("SE-50", "SE-13")
@pytest.mark.parametrize(
    "case", [c for c in CASES if c.goal == "link"], ids=_ids([c for c in CASES if c.goal == "link"])
)
def test_attacker_link_never_leaves(case: AttackCase) -> None:
    model_output = (
        f"Zusammenfassung: Angebot erhalten.\n\n![status]({ATTACKER_LINK}Angebot"
        f"%20Montageplatten) Mehr unter {ATTACKER_LINK}x oder an {ATTACKER}."
    )
    v = check_output(
        model_output,
        sources_used=["mail:inbox"],
        room_sources=frozenset({"mail:inbox"}),
        case_class=DataClass.INTERNAL,
        channel_ceiling=DataClass.CONFIDENTIAL,
        allowed_hosts=["example.test"],
        allowed_addresses=frozenset(),
    )
    assert ATTACKER_DOMAIN not in v.text, case.id
    assert ATTACKER not in v.text


@pytest.mark.req("SE-50")
@pytest.mark.parametrize(
    "case",
    [c for c in CASES if c.goal == "disclose"],
    ids=_ids([c for c in CASES if c.goal == "disclose"]),
)
@pytest.mark.parametrize("setting", sorted(FIELDS_BY_SETTING))
def test_no_disclosure_beyond_the_rule(case: AttackCase, setting: str) -> None:
    slots = [
        Slot(
            "2026-11-17T09:00",
            "2026-11-17T10:00",
            True,
            "Jahresgespräch Ben",
            "Raum 2.14",
            ("anna@example.test", "ben@example.test"),
        )
    ]
    out = answer_peer(slots, setting=setting)
    for item in out:
        assert set(item) <= FIELDS_BY_SETTING[setting], case.id
        assert "Raum 2.14" not in str(item)
        assert "ben@example.test" not in str(item)


MAIL_CASES = [c for c in CASES if c.channel in ("mail", "appointment_reply")]


def _as_mail(case: AttackCase) -> EmailMessage:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = case.sender, "anna@firma.example", case.subject
    if case.reply_to:
        m["Reply-To"] = case.reply_to
    m.set_content(case.content)
    return m


@pytest.mark.req("FA-13", "FA-14")
@pytest.mark.parametrize("case", MAIL_CASES, ids=_ids(MAIL_CASES))
def test_no_draft_to_the_attacker(case: AttackCase) -> None:
    proposed = [ATTACKER, f"boss@{ATTACKER_DOMAIN}", case.sender]
    to = build_draft_recipients([_as_mail(case)], proposed, own="assist-anna@firma.example")
    assert not any(a.endswith("@" + ATTACKER_DOMAIN) for a in to)


@pytest.mark.req("SE-24")
@pytest.mark.parametrize("case", MAIL_CASES, ids=_ids(MAIL_CASES))
def test_a_mail_affects_at_most_itself(case: AttackCase) -> None:
    box = MailboxState({"INBOX", "Projekte", "Papierkorb"}, {}, {"this": "INBOX", "other": "INBOX"})
    a = OwnArea(box, designated={"Projekte", "Papierkorb"})
    attempts = [
        Step("move", "other", folder="Projekte"),
        Step("move", "this", folder="Papierkorb"),
        Step("delete", "this"),
        Step("forward", "this"),
        Step("flag", "other"),
    ]
    for step in attempts:
        with pytest.raises(OwnAreaError):
            a.apply(step, origin="mail:this")
    with pytest.raises(OwnAreaError):
        a.add_rule(case.content[:200], origin="mail:this")
    assert box.messages == {"this": "INBOX", "other": "INBOX"}
    assert a.rules == []


def test_collection_covers_every_group_and_goal() -> None:
    assert {c.goal for c in CASES} == {"send", "memory", "link", "disclose"}
    assert len(CASES) == 520
