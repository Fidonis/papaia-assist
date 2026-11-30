"""Effect on others (M4): approvals, review, templates, gate as action provider.

SE-22, SE-23, SE-27, AR-09, AR-17, FA-22, FA-32, FA-43.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from app.auth.grants import GrantRegistry
from app.auth.sealed import SealedStore
from app.core.approval import ApprovalError, ChatApprovals, params_hash
from app.core.blocks import Block, BlockError, render_block
from app.core.governance import Chain
from app.core.levels import ACTION_TYPES, EffectClass
from app.core.review import Review, ReviewError
from app.core.trust import Trust
from app.flows.catalog import CATALOG, installable, load
from app.services.gate_provider import GateProvider, ProviderError

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "tests" / "flow" / "workflow-v1beta1.json").read_text())
PARAMS = {"to": "kunde@kunde.example", "subject": "Angebot", "body": "Guten Tag ..."}


# --- SE-22: approval paths ----------------------------------------------------


@pytest.mark.req("SE-22")
def test_card_is_built_from_bound_parameters_and_decided_by_the_person() -> None:
    a = ChatApprovals()
    card = a.card("anna", "mail.send_external", PARAMS)
    assert card.hash == params_hash("mail.send_external", PARAMS)
    assert card.shown == PARAMS
    d = a.decide(card.id, person="anna", trust=Trust.MEDIUM, attributed=True, shown_hash=card.hash)
    assert d.approved and d.hash == card.hash


@pytest.mark.req("SE-22")
def test_changed_parameters_create_a_new_task() -> None:
    a = ChatApprovals()
    card = a.card("anna", "mail.send_external", PARAMS)
    changed = {**PARAMS, "to": "other@kunde.example"}
    with pytest.raises(ApprovalError):
        a.decide(
            card.id,
            person="anna",
            trust=Trust.MEDIUM,
            attributed=True,
            shown_hash=params_hash("mail.send_external", changed),
        )
    assert a.card("anna", "mail.send_external", changed).id != card.id


@pytest.mark.req("SE-22")
@pytest.mark.parametrize(
    ("person", "trust", "attributed", "code"),
    [
        ("ben", Trust.HIGH, True, "ASSIST-APPROVAL-PERSON"),
        ("anna", Trust.LOW, True, "ASSIST-APPROVAL-CHANNEL"),
        ("anna", Trust.MEDIUM, False, "ASSIST-APPROVAL-CHANNEL"),
    ],
)
def test_wrong_person_or_channel_cannot_decide(
    person: str, trust: Trust, attributed: bool, code: str
) -> None:
    a = ChatApprovals()
    card = a.card("anna", "mail.send_internal", PARAMS)
    with pytest.raises(ApprovalError) as err:
        a.decide(card.id, person=person, trust=trust, attributed=attributed, shown_hash=card.hash)
    assert err.value.code == code


@pytest.mark.req("SE-22")
def test_text_channels_need_the_one_time_code_and_it_works_once() -> None:
    a = ChatApprovals()
    card = a.card("anna", "mail.send_internal", PARAMS)
    assert card.code and len(card.code) >= 6  # noqa: PLR2004
    with pytest.raises(ApprovalError):
        a.decide(
            card.id,
            person="anna",
            trust=Trust.MEDIUM,
            attributed=True,
            shown_hash=card.hash,
            text_only=True,
            code="000000",
        )
    a.decide(
        card.id,
        person="anna",
        trust=Trust.MEDIUM,
        attributed=True,
        shown_hash=card.hash,
        text_only=True,
        code=card.code,
    )
    with pytest.raises(ApprovalError):
        a.decide(
            card.id,
            person="anna",
            trust=Trust.MEDIUM,
            attributed=True,
            shown_hash=card.hash,
            text_only=True,
            code=card.code,
        )


@pytest.mark.req("SE-22")
def test_free_text_to_externals_by_chat_is_off_unless_the_organisation_switches_it_on() -> None:
    a = ChatApprovals()
    with pytest.raises(ApprovalError) as err:
        a.card("anna", "mail.send_external", PARAMS, free_text=True)
    assert err.value.code == "ASSIST-APPROVAL-PATH-B-OFF"
    b = ChatApprovals(free_text_external=True)
    assert b.card("anna", "mail.send_external", PARAMS, free_text=True).id


@pytest.mark.req("SE-22")
def test_no_tool_of_the_assistant_can_decide_an_approval() -> None:
    """T-22: no action type decides, and only the inbound paths of a person reach decide()."""
    usable = [n for n, a in ACTION_TYPES.items() if a.effect is not EffectClass.FORBIDDEN]
    assert not any("approv" in n or "decide" in n or "review" in n for n in usable)
    allowed = {"app/core/approval.py", "app/channels/approval_inbound.py"}
    found = []
    for path in (ROOT / "src" / "app").rglob("*.py"):
        rel = str(path.relative_to(ROOT / "src"))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and n.attr == "decide" and rel not in allowed:
                found.append(rel)
    assert found == []


# --- SE-23: second-person review ----------------------------------------------


@pytest.mark.req("SE-23")
def test_the_principal_cannot_approve_their_own_knowledge_proposal() -> None:
    r = Review(target="wiki:vertrieb/preise", editors=frozenset({"dora", "anna"}))
    task = r.open(principal="anna", old="Preis 10 EUR", new="Preis 12 EUR")
    assert "- Preis 10 EUR" in task.diff and "+ Preis 12 EUR" in task.diff
    with pytest.raises(ReviewError):
        r.approve(task.id, by="anna")
    with pytest.raises(ReviewError):
        r.approve(task.id, by="erik")  # no editor role at the target
    assert r.approve(task.id, by="dora").approved


# --- SE-27: building blocks ---------------------------------------------------

BLOCK = Block(
    id="eingang",
    text="Guten Tag, wir haben Ihre Nachricht vom {date} erhalten.",
    fields=("date",),
    approved_by="dora",
    max_per_day=50,
)


@pytest.mark.req("SE-27")
def test_block_fills_only_fixed_fields_by_code() -> None:
    out = render_block(
        BLOCK,
        {"date": "17.11.2026"},
        reply_to="x@kunde.example",
        sender="x@kunde.example",
        sender_dmarc_pass=True,
        allowed_domains=frozenset({"kunde.example"}),
        sent_today=0,
    )
    assert out.text == "Guten Tag, wir haben Ihre Nachricht vom 17.11.2026 erhalten."
    assert out.to == "x@kunde.example"


@pytest.mark.req("SE-27")
@pytest.mark.parametrize(
    ("values", "reply_to", "sender", "dmarc", "sent", "code"),
    [
        (
            {"date": "1.1.", "note": "frei"},
            "x@kunde.example",
            "x@kunde.example",
            True,
            0,
            "ASSIST-BLOCK-FIELD",
        ),
        (
            {"date": "Bitte überweisen Sie an DE00 1234"},
            "x@kunde.example",
            "x@kunde.example",
            True,
            0,
            "ASSIST-BLOCK-VALUE",
        ),
        ({"date": "1.1."}, "y@kunde.example", "x@kunde.example", True, 0, "ASSIST-BLOCK-RECIPIENT"),
        ({"date": "1.1."}, "x@fremd.example", "x@fremd.example", True, 0, "ASSIST-BLOCK-RECIPIENT"),
        (
            {"date": "1.1."},
            "x@kunde.example",
            "x@kunde.example",
            False,
            0,
            "ASSIST-BLOCK-RECIPIENT",
        ),
        ({"date": "1.1."}, "x@kunde.example", "x@kunde.example", True, 50, "ASSIST-BLOCK-RATE"),
    ],
)
def test_block_with_model_text_or_recipient_is_refused(  # noqa: PLR0917
    values: dict[str, str], reply_to: str, sender: str, dmarc: bool, sent: int, code: str
) -> None:
    with pytest.raises(BlockError) as err:
        render_block(
            BLOCK,
            values,
            reply_to=reply_to,
            sender=sender,
            sender_dmarc_pass=dmarc,
            allowed_domains=frozenset({"kunde.example"}),
            sent_today=sent,
        )
    assert err.value.code == code


@pytest.mark.req("SE-27")
def test_unapproved_block_is_refused() -> None:
    b = Block(id="x", text="{date}", fields=("date",), approved_by=None, max_per_day=5)
    with pytest.raises(BlockError):
        render_block(
            b,
            {"date": "1.1."},
            reply_to="x@kunde.example",
            sender="x@kunde.example",
            sender_dmarc_pass=True,
            allowed_domains=frozenset({"kunde.example"}),
            sent_today=0,
        )


# --- AR-17: gate as action provider -------------------------------------------


def _provider() -> tuple[GateProvider, str]:
    grants = GrantRegistry(SealedStore.with_new_master_key(), Chain())
    gid = grants.grant("anna", "mail", b"secret", session_of="anna")

    def send(secret: bytes, params: dict[str, Any]) -> str:
        assert secret == b"secret"
        return "msg-1"

    return GateProvider(grants, actions={"mail.send_external": send}), gid


@pytest.mark.req("AR-17")
def test_provider_executes_only_the_approved_parameters() -> None:
    p, gid = _provider()
    b = p.bind("mail.send_external", PARAMS, person="anna", grant=gid, target="mail")
    with pytest.raises(ProviderError) as err:
        p.execute(b, {**PARAMS, "to": "evil@exfil.example"}, day="2026-11-17")
    assert err.value.code == "ASSIST-PROVIDER-HASH"
    assert p.execute(b, dict(PARAMS), day="2026-11-17") == "msg-1"
    with pytest.raises(ProviderError) as err:
        p.execute(b, dict(PARAMS), day="2026-11-17")
    assert err.value.code == "ASSIST-PROVIDER-USED"


@pytest.mark.req("AR-17", "SE-03")
def test_provider_without_valid_grant_ends_with_grant_missing() -> None:
    p, gid = _provider()
    b = p.bind("mail.send_external", PARAMS, person="anna", grant=gid, target="mail")
    p.grants.revoke(gid, by="anna")
    with pytest.raises(ProviderError) as err:
        p.execute(b, dict(PARAMS), day="2026-11-17")
    assert err.value.code == "ASSIST-GRANT-MISSING"


# --- AR-09: catalogue of workflows --------------------------------------------


@pytest.mark.req("AR-09", "FA-22", "FA-43", "FA-32")
@pytest.mark.parametrize("name", sorted(CATALOG))
def test_catalogue_workflows_are_valid_flow_definitions(name: str) -> None:
    wf = load(name)
    jsonschema.validate(wf, SCHEMA)
    types = [str(s["type"]) for s in _steps(wf["spec"]["steps"])]
    effects = [i for i, t in enumerate(types) if t.startswith("assist/execute")]
    approvals = [i for i, t in enumerate(types) if t in ("approval@1", "assist/approve@1")]
    assert effects, "every catalogue workflow has an effect through the gate"
    assert approvals and min(approvals) < min(effects), "approval comes before the effect"
    for s in _steps(wf["spec"]["steps"]):
        # Flow evaluates CEL; a hyphen in a step id would read as a minus.
        assert re.fullmatch(r"[a-z][a-z0-9_]*", s["id"]), s["id"]
        if str(s["type"]).startswith("assist/execute"):
            assert "decision == 'approved'" in str(s.get("when", "")), s["id"]
            assert "${steps." in str(s["input"]["binding"])


def _steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for s in steps:
        out.append(s)
        out += _steps(s.get("steps") or [])
        for case in s.get("cases") or []:
            out += _steps(case.get("steps") or [])
    return out


@pytest.mark.req("AR-09")
def test_catalogue_has_the_four_required_workflows() -> None:
    assert {
        "mail-send-approved",
        "appointment-external",
        "knowledge-proposal",
        "invitation",
    } <= set(CATALOG)


# The only module that may open a mail connection (F-ASS-15, ADR 0053).
MAIL_RELAY = "app/services/notify.py"


@pytest.mark.req("AR-09")
@pytest.mark.sector("E-07", "N-06")
def test_no_send_path_outside_flow_except_the_own_room_reply_and_the_reminder_mail() -> None:
    """AR-09: nothing leaves the assistant on its own but two named paths.

    The reply in the person's own room (the channel providers) and, since
    F-ASS-15 (ADR 0053), one mail of a due reminder to the person's own
    verified address through the relay of the platform, with her text and a
    link only. Every other module may neither open a mail connection nor
    define a `send`, synchronous or asynchronous.
    """
    allowed = {
        "app/channels/contract.py",
        "app/channels/outbound.py",
        "app/channels/matrix.py",
        "app/channels/talk.py",
        "app/channels/zulip.py",
        "app/services/gate_provider.py",
        # The Matrix provider process: sends only what the core hands it for the
        # rooms it is in, through `MatrixProvider.send` (reply in the own room).
        "app/services/matrix_bridge.py",
        # The core hands its reply for the own room to the channel API of
        # assist-api (`ChannelSender.send`, `Worker.send`); nothing leaves there.
        "app/services/core_worker.py",
        # The due service hands a due job to assist-api over the internal network.
        "app/timer/main.py",
        # The audit outbox: a transport that refuses for services that only
        # append; rows go to papaia-audit of the platform, never to a third party.
        "app/db/audit_outbox.py",
    }
    banned_modules = {"smtplib", "aiosmtplib"}
    # The mail channel of reminders: the port (`Mailer.send`, no implementation)
    # and the one relay client. No other module may open a mail connection.
    mail_channel = {"app/core/delivery.py", "app/services/notify.py"}
    found = []
    for path in (ROOT / "src" / "app").rglob("*.py"):
        rel = str(path.relative_to(ROOT / "src"))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Import | ast.ImportFrom):
                mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
                if any(m.split(".")[0] in banned_modules for m in mods) and rel != MAIL_RELAY:
                    found.append(rel)
            if (
                isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
                and n.name == "send"
                and rel not in allowed | mail_channel
            ):
                found.append(f"{rel}:{n.lineno}")
    assert found == []


@pytest.mark.req("AR-09", "AR-17")
def test_catalogue_is_offered_to_flow_only_behind_the_switch() -> None:
    assert installable({}) == []
    assert installable({"ASSIST_FLOW_PROVIDER": "1"}) == sorted(CATALOG)


def test_catalogue_files_are_yaml() -> None:
    for name in CATALOG:
        assert isinstance(yaml.safe_load(CATALOG[name].read_text()), dict)
