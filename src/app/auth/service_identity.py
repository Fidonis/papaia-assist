"""Own service identity for every team and function assistant (SE-05).

Each such assistant gets its own confidential Keycloak client with a service
account and no default roles. A role that opens a source is granted only by
the person responsible for that source and confirmed by a second person
while the platform's four-eyes setting is on; off, the responsible person may
confirm her own grant and the chain records the self-approval (ADR 0071).
Broad roles are refused: only roles of the form `src:<source>` or
`team:<team>` are grantable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.core import four_eyes
from app.core.governance import Chain

_NARROW = re.compile(r"^(src|team):[a-z0-9][a-z0-9._-]{0,62}$")


class IdentityError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def client_for(assistant: str, principal: str) -> dict[str, Any]:
    """Keycloak client representation for a team or function assistant."""
    if not principal.startswith(("team:", "function:")):
        raise IdentityError(
            "personal assistants act with their person's rights", "ASSIST-IDENTITY-PERSONAL"
        )
    return {
        "clientId": f"assist-svc-{assistant}",
        "protocol": "openid-connect",
        "publicClient": False,
        "serviceAccountsEnabled": True,
        "standardFlowEnabled": False,
        "directAccessGrantsEnabled": False,
        "implicitFlowEnabled": False,
        "fullScopeAllowed": False,
        "defaultClientScopes": [],
        "optionalClientScopes": [],
        "attributes": {"assist.principal": principal},
    }


@dataclass
class _Pending:
    role: str
    granted_by: str


@dataclass
class RoleGrants:
    chain: Chain
    source_owners: dict[str, str]  # role -> person responsible for the source
    pending: dict[tuple[str, str], _Pending] = field(default_factory=dict)
    granted: dict[str, set[str]] = field(default_factory=dict)
    catalog: four_eyes.CatalogSource = four_eyes.no_catalog

    def request(self, assistant: str, role: str, *, by: str) -> None:
        if not _NARROW.fullmatch(role):
            raise IdentityError(f"{role} is a broad role", "ASSIST-IDENTITY-BROAD-ROLE")
        if self.source_owners.get(role) != by:
            raise IdentityError(
                "only the person responsible for the source grants it", "ASSIST-IDENTITY-NOT-OWNER"
            )
        self.pending[(assistant, role)] = _Pending(role, by)

    def confirm(self, assistant: str, role: str, *, by: str) -> None:
        p = self.pending.get((assistant, role))
        if p is None:
            raise IdentityError("nothing to confirm", "ASSIST-IDENTITY-NOT-OWNER")
        decision = four_eyes.person_rule(self.catalog, requester=p.granted_by, approver=by)
        if not decision.allowed:
            raise IdentityError(
                "a second person must confirm while four eyes are on",
                "ASSIST-MANDATE-SELF-APPROVAL",
            )
        del self.pending[(assistant, role)]
        self.granted.setdefault(assistant, set()).add(role)
        facts = {"role": role, "granted_by": p.granted_by}
        if decision.self_approval:
            facts[four_eyes.SELF_APPROVAL_FACT] = "true"
        self.chain.append("role.granted", actor=by, subject=assistant, facts=facts)

    def roles(self, assistant: str) -> frozenset[str]:
        return frozenset(self.granted.get(assistant, set()))
