"""Review of shared content follows the platform's four-eyes setting (OPS-18, E-18, Ä-52).

`approvals.four_eyes` in the platform catalog decides whether the proposer may
approve her own proposal: on (and always in profile `kritis`) she may not;
off, a proposer with the editor role may, and the audit row carries
`selbstfreigabe: true`. Content from the class confidential up keeps the
second person in every case. Assist keeps no setting of its own.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.audit import validate_event
from papaia_kit.catalog import Catalog, parse_services
from standins.catalog import document

from app.auth.audit import AuditLog
from app.core.content import DataClass
from app.core.review import Review, ReviewError
from app.errors import CATALOG

ROOT = Path(__file__).resolve().parents[2]
TARGET = "wiki:vertrieb/preise"
EDITORS = frozenset({"dora", "gerd"})


def catalog(**extra: Any) -> Catalog:
    return parse_services(json.dumps({**document(), **extra}).encode())


STANDARD_DEFAULT = catalog()
STANDARD_ON = catalog(approvals={"four_eyes": "on"})
STANDARD_OFF = catalog(approvals={"four_eyes": "off"})
KRITIS = catalog(security_profile="kritis", approvals={"four_eyes": "on"})


class Rows:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.log = AuditLog(emit=self.rows.append)


def review(
    source: Callable[[], Catalog | None],
    rows: Rows,
    *,
    data_class: DataClass = DataClass.INTERNAL,
) -> Review:
    return Review(
        target=TARGET, editors=EDITORS, data_class=data_class, catalog=source, audit=rows.log
    )


def propose(r: Review) -> str:
    return r.open(principal="dora", old="Preis 10 EUR", new="Preis 12 EUR", correlation_id="c-1").id


@pytest.mark.req("SE-23")
@pytest.mark.parametrize("source", [STANDARD_ON, KRITIS], ids=["setting-on", "kritis"])
def test_with_four_eyes_on_the_proposer_is_refused(source: Catalog) -> None:
    rows = Rows()
    r = review(lambda: source, rows)
    task = propose(r)
    with pytest.raises(ReviewError) as refused:
        r.approve(task, by="dora", correlation_id="c-2")
    assert refused.value.code == "ASSIST-REVIEW-SELF"
    assert r.reviewers("dora") == frozenset({"gerd"})
    # The second person decides; the task stayed open after the refusal.
    outcome = r.approve(task, by="gerd", correlation_id="c-3")
    assert outcome.approved and outcome.by == "gerd" and not outcome.self_approval
    denied = [x for x in rows.rows if x["result"] == "denied"]
    assert [(x["sub"], x["error_code"], x["correlation_id"]) for x in denied] == [
        ("dora", "ASSIST-REVIEW-SELF", "c-2")
    ]
    assert "detail" not in denied[0] or "selbstfreigabe" not in (denied[0]["detail"] or {})


@pytest.mark.req("SE-23")
@pytest.mark.parametrize("source", [STANDARD_OFF, STANDARD_DEFAULT], ids=["off", "default"])
def test_with_four_eyes_off_the_proposer_approves_with_the_audit_flag(source: Catalog) -> None:
    rows = Rows()
    r = review(lambda: source, rows)
    task = propose(r)
    assert r.reviewers("dora") == EDITORS
    outcome = r.approve(task, by="dora", correlation_id="c-2")
    assert outcome.approved and outcome.by == "dora" and outcome.self_approval
    decided = [x for x in rows.rows if x["operation"] == "review.decide"]
    assert len(decided) == 1
    row = decided[0]
    assert row["result"] == "allowed" and row["sub"] == "dora"
    assert row["detail"] == {"selbstfreigabe": True}
    assert row["correlation_id"] == "c-2"
    validate_event(row)


@pytest.mark.req("SE-23")
def test_both_persons_stand_in_the_audit_of_a_reviewed_proposal() -> None:
    rows = Rows()
    r = review(lambda: STANDARD_ON, rows)
    task = propose(r)
    r.approve(task, by="gerd", correlation_id="c-2")
    assert [(x["operation"], x["sub"], x["result"]) for x in rows.rows] == [
        ("review.propose", "dora", "allowed"),
        ("review.decide", "gerd", "allowed"),
    ]
    for row in rows.rows:
        validate_event(row)
        assert row["object_ref"] == {"type": "review_task", "id": task}
        assert "selbstfreigabe" not in (row.get("detail") or {})
        # Never the content of the proposal.
        assert "Preis" not in json.dumps(row)


@pytest.mark.req("SE-23")
@pytest.mark.parametrize(
    "source",
    [lambda: None, object, lambda: {"approvals": {"four_eyes": "off"}}],
    ids=["no-catalog", "not-a-catalog", "raw-mapping"],
)
def test_without_a_checked_catalog_four_eyes_stay_on(source: Callable[[], Any]) -> None:
    r = review(source, Rows())
    task = propose(r)
    with pytest.raises(ReviewError) as refused:
        r.approve(task, by="dora")
    assert refused.value.code == "ASSIST-REVIEW-SELF"


@pytest.mark.req("SE-23")
def test_a_catalog_that_cannot_be_read_keeps_four_eyes_on() -> None:
    def broken() -> Catalog | None:
        raise OSError("unreadable")

    r = review(broken, Rows())
    task = propose(r)
    with pytest.raises(ReviewError) as refused:
        r.approve(task, by="dora")
    assert refused.value.code == "ASSIST-REVIEW-SELF"


@pytest.mark.req("SE-23")
def test_the_default_review_keeps_the_second_person() -> None:
    r = Review(target=TARGET, editors=EDITORS)
    task = r.open(principal="dora", old="a", new="b")
    with pytest.raises(ReviewError):
        r.approve(task.id, by="dora")


@pytest.mark.req("SE-23")
@pytest.mark.parametrize("cls", [DataClass.CONFIDENTIAL, DataClass.RESTRICTED])
def test_confidential_content_keeps_the_second_person_with_the_setting_off(
    cls: DataClass,
) -> None:
    r = review(lambda: STANDARD_OFF, Rows(), data_class=cls)
    task = propose(r)
    assert r.reviewers("dora") == frozenset({"gerd"})
    with pytest.raises(ReviewError) as refused:
        r.approve(task, by="dora")
    assert refused.value.code == "ASSIST-REVIEW-SELF"
    assert r.approve(task, by="gerd").approved


@pytest.mark.req("SE-23")
def test_with_the_setting_off_the_proposer_still_needs_the_editor_role() -> None:
    rows = Rows()
    r = Review(
        target=TARGET,
        editors=frozenset({"gerd"}),
        data_class=DataClass.INTERNAL,
        catalog=lambda: STANDARD_OFF,
        audit=rows.log,
    )
    task = r.open(principal="erik", old="a", new="b")
    with pytest.raises(ReviewError) as refused:
        r.approve(task.id, by="erik")
    assert refused.value.code == "ASSIST-REVIEW-ROLE"
    assert rows.rows[-1]["result"] == "denied"
    assert rows.rows[-1]["error_code"] == "ASSIST-REVIEW-ROLE"


@pytest.mark.req("SE-23")
def test_the_setting_is_read_for_every_decision() -> None:
    """A change in the catalog applies to the next decision, without a restart."""
    current = {"catalog": STANDARD_ON}
    r = review(lambda: current["catalog"], Rows())
    first, second = propose(r), propose(r)
    with pytest.raises(ReviewError):
        r.approve(first, by="dora")
    current["catalog"] = STANDARD_OFF
    assert r.approve(second, by="dora").self_approval


@pytest.mark.req("SE-23")
def test_a_rejection_by_the_proposer_carries_no_self_approval_flag() -> None:
    rows = Rows()
    r = review(lambda: STANDARD_OFF, rows)
    task = propose(r)
    outcome = r.approve(task, by="dora", approve=False)
    assert not outcome.approved and not outcome.self_approval
    assert "selbstfreigabe" not in (rows.rows[-1].get("detail") or {})


@pytest.mark.req("SE-23")
@pytest.mark.parametrize("by", ["", "x" * 256, 7, None, "dora\n", "../dora"])
def test_the_reviewer_is_checked_at_the_boundary(by: Any) -> None:
    r = review(lambda: STANDARD_OFF, Rows())
    task = propose(r)
    with pytest.raises(ValueError, match="person"):
        r.approve(task, by=by)


@pytest.mark.req("SE-23")
@pytest.mark.parametrize("task_id", ["", "nope", "a" * 33, 5, None])
def test_an_unknown_task_is_refused_and_audited(task_id: Any) -> None:
    rows = Rows()
    r = review(lambda: STANDARD_OFF, rows)
    propose(r)
    with pytest.raises(ReviewError) as refused:
        r.approve(task_id, by="gerd", correlation_id="c-9")
    assert refused.value.code == "ASSIST-REVIEW-UNKNOWN"
    assert rows.rows[-1]["result"] == "denied" and rows.rows[-1]["object_ref"] is None


@pytest.mark.req("SE-23")
def test_the_self_review_message_names_the_missing_second_person() -> None:
    assert "second person" in CATALOG["ASSIST-REVIEW-SELF"]


@pytest.mark.req("SE-23")
def test_assist_keeps_no_four_eyes_setting_of_its_own() -> None:
    """OPS-18 A3: the only setting is `approvals.four_eyes` in the platform catalog."""
    own = re.compile(r"ASSIST_[A-Z_]*(FOUR_EYES|SELF_APPROVAL|SINGLE_ADMIN|SIZE_PROFILE)")
    found = [
        str(p.relative_to(ROOT))
        for base in ("src", "deploy", "docker")
        for p in (ROOT / base).rglob("*")
        if p.is_file()
        and p.suffix in {".py", ".yml", ".yaml", ".example", ".conf", ".md"}
        and own.search(p.read_text(encoding="utf-8", errors="replace"))
    ]
    assert found == []
