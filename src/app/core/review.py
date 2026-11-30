"""Review by a second person for shared content (SE-23, OPS-18).

Not the principal approves, but who holds the editor role at the target. The
task shows the exact difference as plain text.

Whether the principal may approve her own proposal is the platform's one
four-eyes setting `approvals.four_eyes` in the catalog (E-18, Ä-52), read
with the kit for every decision; Assist keeps no setting of its own. On, and
always in profile `kritis`, the principal is refused (`ASSIST-REVIEW-SELF`)
and a second editor decides. Off, a principal with the editor role may
approve, and the audit row carries `selbstfreigabe: true`. The kit fails
closed: no catalog, an unreadable one or any value but exactly `off` count as
on. Content from the class confidential up keeps the second person in every
case (sicherheit 1.3). Every proposal and every decision, refused or not, is
one `papaia.audit/1` row with the correlation id; never the content.
"""

from __future__ import annotations

import difflib
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from papaia_kit.catalog import Catalog, four_eyes_required, review_decision

from app.auth.audit import AuditLog
from app.core.content import DataClass

# The subject rule of `papaia.audit/1`: a person id goes into the row as it is.
_PERSON = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@|+-]{0,254}")
_TASK = re.compile(r"[0-9a-f]{32}")
_CORRELATION = re.compile(r"[A-Za-z0-9-]{1,64}")


class ReviewError(PermissionError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ReviewTask:
    id: str
    target: str
    principal: str
    diff: str
    new: str


@dataclass(frozen=True)
class ReviewOutcome:
    task: str
    approved: bool
    by: str
    # The principal approved her own proposal while four eyes were off.
    self_approval: bool = False


def plain_diff(old: str, new: str) -> str:
    lines = difflib.ndiff(old.splitlines(), new.splitlines())
    return "\n".join(x for x in lines if x[:2] in ("- ", "+ "))


def _no_catalog() -> Catalog | None:
    return None


def _person(value: object) -> str:
    if not isinstance(value, str) or not _PERSON.fullmatch(value):
        raise ValueError("the person is not a valid id")
    return value


def _is_task_id(value: object) -> bool:
    return isinstance(value, str) and _TASK.fullmatch(value) is not None


def _correlation(value: object) -> str:
    """The caller's correlation id, or a new one where it breaks the audit rule."""
    if isinstance(value, str) and _CORRELATION.fullmatch(value):
        return value
    return uuid.uuid4().hex


@dataclass
class Review:
    target: str
    editors: frozenset[str]
    # Unknown content counts as the highest class: the second person stays.
    data_class: DataClass = DataClass.RESTRICTED
    catalog: Callable[[], Catalog | None] = _no_catalog
    audit: AuditLog = field(default_factory=AuditLog)
    _open: dict[str, ReviewTask] = field(default_factory=dict)

    def _platform(self) -> Catalog | None:
        if self.data_class >= DataClass.CONFIDENTIAL:
            return None  # no catalog: the kit keeps four eyes on
        try:
            return self.catalog()
        except Exception:  # noqa: BLE001 - an unreadable catalog keeps four eyes on
            return None

    def second_person_required(self) -> bool:
        return four_eyes_required(self._platform())

    def open(
        self, *, principal: str, old: str, new: str, correlation_id: str | None = None
    ) -> ReviewTask:
        _person(principal)
        t = ReviewTask(uuid.uuid4().hex, self.target, principal, plain_diff(old, new), new)
        self._open[t.id] = t
        self.audit.review(
            sub=principal,
            correlation_id=_correlation(correlation_id),
            operation="review.propose",
            task=t.id,
        )
        return t

    def reviewers(self, principal: str) -> frozenset[str]:
        if self.second_person_required():
            return self.editors - {principal}
        return self.editors

    def approve(
        self,
        task_id: str,
        *,
        by: str,
        approve: bool = True,
        correlation_id: str | None = None,
    ) -> ReviewOutcome:
        _person(by)
        cid = _correlation(correlation_id)
        t = self._open.get(task_id) if _is_task_id(task_id) else None
        if t is None:
            self._refuse(by, cid, None, "ASSIST-REVIEW-UNKNOWN")
            raise ReviewError("the review task is unknown or decided", "ASSIST-REVIEW-UNKNOWN")
        decision = review_decision(self._platform(), submitter=t.principal, approver=by)
        if not decision.allowed:
            self._refuse(by, cid, t.id, "ASSIST-REVIEW-SELF")
            raise ReviewError(
                "the principal cannot review their own proposal while four eyes are on",
                "ASSIST-REVIEW-SELF",
            )
        if by not in self.editors:
            self._refuse(by, cid, t.id, "ASSIST-REVIEW-ROLE")
            raise ReviewError("only an editor of the target can review", "ASSIST-REVIEW-ROLE")
        del self._open[task_id]
        # The flag marks an approval only; withdrawing the own proposal is none.
        own = decision.self_approval and approve
        self.audit.review(
            sub=by,
            correlation_id=cid,
            operation="review.decide",
            task=t.id,
            detail=dict(decision.audit_detail) if own else None,
        )
        return ReviewOutcome(task_id, approve, by, self_approval=own)

    def _refuse(self, by: str, cid: str, task: str | None, code: str) -> None:
        self.audit.review(
            sub=by,
            correlation_id=cid,
            operation="review.decide",
            task=task,
            refused=code,
        )
