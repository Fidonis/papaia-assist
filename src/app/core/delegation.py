"""Delegation (SE-40) and the private content of personal assistants (SE-41).

Delegation follows Flow ADR 0058: limited to 90 days, to exactly one person,
never more than the delegator's own rights and never a right the deputy does
not hold; received rights are not passed on; every act is recorded as
"X für Y". The personal memory is never delegated.

Superiors and administrators see no contents of personal assistants. A
break-glass access follows Flow ADR 0060: activated by a person with the
break-glass role (not by the administrator alone), with a reason, for 1 to
240 minutes, confirmed before any content is shown by a person with a
confirming role and a reason. That person differs from the one who activated
it while the platform's four-eyes setting is on; off, the activating person
may confirm herself and the chain records the self-approval (ADR 0071). It
enters the governance chain and the affected person is told. Reasons stay
out of the chain.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.core import four_eyes
from app.core.governance import Chain, Entry

MAX_DAYS = 90
NEVER_DELEGATED = frozenset({"memory.read", "memory.write"})
BREAKGLASS_ROLE = "assist-breakglass"
CONFIRM_ROLES = frozenset({"assist-admin", BREAKGLASS_ROLE})
MAX_BREAKGLASS_MIN = 240


class DelegationError(PermissionError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Delegation:
    id: str
    delegator: str
    deputy: str
    rights: frozenset[str]
    until: datetime
    memory_excluded: bool = True


@dataclass
class Delegations:
    rights: Callable[[str], frozenset[str]]
    chain: Chain
    active: list[Delegation] = field(default_factory=list)

    def create(
        self,
        delegator: str,
        deputy: str,
        rights: frozenset[str],
        *,
        until: datetime,
        now: datetime,
        on_behalf_of: str | None = None,
    ) -> Delegation:
        if on_behalf_of is not None:
            raise DelegationError(
                "a received delegation is not passed on", "ASSIST-DELEGATION-CHAIN"
            )
        if deputy == delegator:
            raise DelegationError("a delegation goes to another person", "ASSIST-DELEGATION-PERSON")
        if not now < until <= now + timedelta(days=MAX_DAYS):
            raise DelegationError("a delegation lasts at most 90 days", "ASSIST-DELEGATION-PERIOD")
        if (
            not rights
            or rights & NEVER_DELEGATED
            or not rights <= self.rights(delegator)
            or not rights <= self.rights(deputy)
        ):
            raise DelegationError(
                "only own rights the deputy also holds", "ASSIST-DELEGATION-RIGHTS"
            )
        if any(x.delegator == delegator and x.until > now for x in self.active):
            raise DelegationError("one deputy at a time", "ASSIST-DELEGATION-ONE")
        g = Delegation(uuid.uuid4().hex, delegator, deputy, rights, until)
        self.active.append(g)
        self.chain.append(
            "delegation.created",
            actor=delegator,
            subject=delegator,
            facts={
                "deputy": deputy,
                "until": until.isoformat(timespec="minutes"),
                "rights": ",".join(sorted(rights)),
            },
        )
        return g

    def may(self, deputy: str, right: str, *, for_person: str, now: datetime) -> bool:
        return right not in NEVER_DELEGATED and any(
            x.deputy == deputy
            and x.delegator == for_person
            and x.until > now
            and right in x.rights
            and right in self.rights(for_person)
            for x in self.active
        )

    def act(self, deputy: str, right: str, *, for_person: str, now: datetime) -> Entry:
        if not self.may(deputy, right, for_person=for_person, now=now):
            raise DelegationError("no delegation for this", "ASSIST-DELEGATION-RIGHTS")
        return self.chain.append(
            "delegation.used",
            actor=deputy,
            subject=for_person,
            facts={"as": f"{deputy} für {for_person}", "right": right},
        )

    def end(self, delegation_id: str, *, by: str) -> None:
        for x in list(self.active):
            if x.id == delegation_id and by in (x.delegator, x.deputy):
                self.active.remove(x)
                self.chain.append(
                    "delegation.ended", actor=by, subject=x.delegator, facts={"deputy": x.deputy}
                )
                return
        raise DelegationError("no such delegation", "ASSIST-DELEGATION-RIGHTS")


@dataclass
class Activation:
    id: str
    person: str
    owner: str
    until: datetime
    confirmed_by: str | None = None


@dataclass
class BreakGlass:
    chain: Chain
    active: list[Activation] = field(default_factory=list)
    notices: list[tuple[str, str]] = field(default_factory=list)
    catalog: four_eyes.CatalogSource = four_eyes.no_catalog

    def activate(
        self,
        person: str,
        roles: frozenset[str],
        *,
        owner: str,
        reason: str,
        minutes: int,
        now: datetime,
    ) -> Activation:
        if BREAKGLASS_ROLE not in roles:
            raise DelegationError("break-glass needs its own role", "ASSIST-BREAKGLASS-ROLE")
        if not reason.strip() or not 1 <= minutes <= MAX_BREAKGLASS_MIN:
            raise DelegationError(
                "a reason and 1 to 240 minutes are required", "ASSIST-BREAKGLASS-TERMS"
            )
        a = Activation(uuid.uuid4().hex, person, owner, now + timedelta(minutes=minutes))
        self.active.append(a)
        self.chain.append(
            "breakglass.activated",
            actor=person,
            subject=owner,
            facts={"activation": a.id, "minutes": minutes, "notify": "owner,isb,dpo,works_council"},
        )
        self.notices.append((owner, a.id))
        return a

    def confirm(
        self, activation_id: str, person: str, roles: frozenset[str], *, reason: str, now: datetime
    ) -> None:
        a = next((x for x in self.active if x.id == activation_id and x.until > now), None)
        if a is None or a.confirmed_by or not roles & CONFIRM_ROLES or not reason.strip():
            raise DelegationError(
                "a person with a confirming role confirms with a reason",
                "ASSIST-BREAKGLASS-SECOND",
            )
        decision = four_eyes.person_rule(self.catalog, requester=a.person, approver=person)
        if not decision.allowed:
            raise DelegationError(
                "a second person confirms while four eyes are on", "ASSIST-BREAKGLASS-SECOND"
            )
        a.confirmed_by = person
        facts = {"activation": a.id}
        if decision.self_approval:
            facts[four_eyes.SELF_APPROVAL_FACT] = "true"
        self.chain.append("breakglass.confirmed", actor=person, subject=a.owner, facts=facts)

    def open_for(self, person: str, owner: str, now: datetime) -> Activation | None:
        return next(
            (
                a
                for a in self.active
                if a.person == person
                and a.owner == owner
                and a.confirmed_by is not None
                and now < a.until
            ),
            None,
        )


@dataclass
class ContentGuard:
    breakglass: BreakGlass

    def read(self, viewer: str, roles: frozenset[str], *, owner: str, now: datetime) -> None:
        if viewer == owner:
            return
        a = self.breakglass.open_for(viewer, owner, now)
        if a is None:
            raise DelegationError(
                "contents of a personal assistant are private", "ASSIST-CONTENT-PRIVATE"
            )
        self.breakglass.chain.append(
            "breakglass.content_viewed", actor=viewer, subject=owner, facts={"activation": a.id}
        )
