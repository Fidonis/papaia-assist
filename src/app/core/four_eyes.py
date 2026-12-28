"""The person rule of every approval in Assist (OPS-18, E-18, Ä-52; ADR 0071).

The platform's one setting `approvals.four_eyes` in the catalog decides for
every approval whether the requesting person may approve alone: the review of
shared content, a mandate or company profile version, a role for a service
identity, the confirmation of an emergency access. On, and always in profile
`kritis`, a second person is needed. Off, the requesting person may approve,
and the record of the approval carries `selbstfreigabe`. Assist keeps no
setting of its own and no exception by data class. The kit decides; no
catalog, an unreadable one or any value but exactly `off` count as on. The
rule covers the person only: role, reason, time limit and audit stay with
each approval.
"""

from __future__ import annotations

from collections.abc import Callable

from papaia_kit.catalog import Catalog, ReviewDecision, review_decision

CatalogSource = Callable[[], Catalog | None]

# The fact the governance chain records for an approval by the requesting person.
SELF_APPROVAL_FACT = "selbstfreigabe"


def no_catalog() -> Catalog | None:
    return None


def read(source: CatalogSource) -> Catalog | None:
    """The catalog in effect, or none when it cannot be read: four eyes stay on."""
    try:
        return source()
    except Exception:  # noqa: BLE001 - an unreadable catalog keeps four eyes on
        return None


def person_rule(source: CatalogSource, *, requester: str, approver: str) -> ReviewDecision:
    """The person rule for an approval by `approver` of what `requester` asked for."""
    return review_decision(read(source), submitter=requester, approver=approver)
