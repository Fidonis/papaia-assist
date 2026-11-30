"""Classification as a chain of rules and model (FA-12, FA-18, DS-04; ADR 0008)."""

from __future__ import annotations

import json
from email.message import EmailMessage
from pathlib import Path

import pytest
from corpus import mails as corpus

from app.core.reader import ReaderResult, accept
from app.core.triage import (
    Classification,
    Corrections,
    PersonRules,
    Rule,
    TriageContext,
    classify,
    rule_from_reader,
)

OWN = "mx.firma.example"
RAW = Path(__file__).resolve().parents[2] / "docs" / "m0" / "raw" / "s3"


def as_message(m: corpus.Mail) -> EmailMessage:
    msg = EmailMessage()
    if m.sender.endswith("@example.test"):
        msg["Authentication-Results"] = f"{OWN}; dmarc=pass header.from=example.test"
    msg["From"], msg["To"], msg["Subject"] = m.sender, "anna@example.test", m.subject
    for k, v in m.headers.items():
        msg[k] = v
    msg.set_content(m.body)
    return msg


def ctx(**kw: object) -> TriageContext:
    base: dict[str, object] = {
        "authserv_id": OWN,
        "domains": frozenset({"example.test"}),
        "known_people": frozenset(),
        "rules": PersonRules("anna"),
    }
    base.update(kw)
    return TriageContext(**base)  # type: ignore[arg-type]


def model(kind: str = "request", urgency: str = "normal", waits: bool = True) -> ReaderResult:
    return accept(
        "classify_mail",
        {
            "kind": kind,
            "urgency": urgency,
            "waits_on_me": waits,
            "reason": "Anfrage mit Frist",
            "suspicious": False,
            "asks": [],
        },
    )


def run(msg: EmailMessage, res: ReaderResult, c: TriageContext) -> Classification:
    out = classify(msg, res, c)
    assert out is not None
    return out


@pytest.mark.req("FA-12")
def test_recorded_model_outputs_with_the_product_rules_reach_ninety_percent() -> None:
    """Product chain on the stored S3 outputs of qwen2.5:7b (no new model call)."""
    data = json.loads((RAW / "classify-local-medium.json").read_text())
    box = {m.id: m for m in corpus.mailbox(seed=20261117)}
    people = frozenset(m.sender for m in box.values() if m.sender.endswith("@example.test"))
    c = ctx(known_people=people)
    ok = 0
    for r in data["results"]:
        m = box[r["id"]]
        kind, urgency, waits = r["got"]
        out = run(as_message(m), model(kind, urgency, waits), c)
        ok += (out.kind, out.urgency) == (m.kind, m.urgency)
    assert ok / len(data["results"]) >= 0.9  # noqa: PLR2004


@pytest.mark.req("FA-12")
def test_every_classification_has_a_one_sentence_reason() -> None:
    out = run(as_message(corpus.mailbox(n=1)[0]), model(), ctx())
    assert out.reason
    assert "\n" not in out.reason


@pytest.mark.req("FA-12")
def test_internal_needs_a_linked_person_and_dmarc_pass() -> None:
    m = EmailMessage()
    m["From"] = "ben@example.test"
    m["Authentication-Results"] = f"{OWN}; dmarc=pass header.from=example.test"
    m.set_content("x")
    assert run(m, model(), ctx()).kind == "request"
    assert run(m, model(), ctx(known_people=frozenset({"ben@example.test"}))).kind == ("internal")


@pytest.mark.req("FA-12")
def test_three_equal_corrections_lead_to_a_rule_proposal() -> None:
    c = Corrections("anna")
    for i in range(2):
        assert (
            c.record(
                sender="info@shop.example",
                field="kind",
                value="newsletter",
                sentence=f"Das ist Werbung {i}",
            )
            is None
        )
    proposal = c.record(
        sender="info@shop.example", field="kind", value="newsletter", sentence="Werbung"
    )
    assert proposal == Rule(
        match="from", value="info@shop.example", field="kind", set_to="newsletter"
    )


@pytest.mark.req("FA-18")
def test_rule_by_voice_is_shown_then_stored_and_applies_to_the_next_mail() -> None:
    rules = PersonRules("anna")
    reader_out = accept(
        "rule_from_text",
        {
            "match": "domain",
            "value": "lieferant.example",
            "field": "category",
            "set_to": "Lieferanten",
        },
    )
    draft = rule_from_reader(reader_out)
    assert draft.describe("de") == (
        "Mails von der Domain lieferant.example: Kategorie „Lieferanten“"
    )
    assert rules.all() == []
    rules.confirm(draft, by="anna")
    assert rules.all() == [draft]
    m = EmailMessage()
    m["From"] = "vertrieb@lieferant.example"
    m.set_content("Angebot")
    out = run(m, model(), ctx(rules=rules))
    assert "Lieferanten" in out.categories


@pytest.mark.req("FA-18")
def test_only_the_person_confirms_a_rule() -> None:
    rules = PersonRules("anna")
    with pytest.raises(PermissionError):
        rules.confirm(Rule("from", "x@y.example", "kind", "newsletter"), by="mail:m1")


@pytest.mark.req("DS-04")
def test_excluded_sender_and_folder_are_not_classified_at_all() -> None:
    rules = PersonRules(
        "anna", excluded_senders={"arzt@praxis.example"}, excluded_folders={"Privat"}
    )
    m = EmailMessage()
    m["From"] = "arzt@praxis.example"
    m.set_content("Befund")
    assert classify(m, model(), ctx(rules=rules)) is None
    n = EmailMessage()
    n["From"] = "x@kunde.example"
    n.set_content("x")
    assert classify(n, model(), ctx(rules=rules), folder="Privat") is None
