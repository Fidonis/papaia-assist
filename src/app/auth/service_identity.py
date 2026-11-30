"""Own service identity for every team and function assistant (SE-05).

Each such assistant gets its own confidential Keycloak client with a service
account and no default roles. A role that opens a source is granted only by
the person responsible for that source and confirmed by a second person.
Broad roles are refused: only roles of the form `src:<source>` or
`team:<team>` are grantable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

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
        if p.granted_by == by:
            raise IdentityError("a second person must confirm", "ASSIST-MANDATE-SELF-APPROVAL")
        del self.pending[(assistant, role)]
        self.granted.setdefault(assistant, set()).add(role)
        self.chain.append(
            "role.granted",
            actor=by,
            subject=assistant,
            facts={"role": role, "granted_by": p.granted_by},
        )

    def roles(self, assistant: str) -> frozenset[str]:
        return frozenset(self.granted.get(assistant, set()))
