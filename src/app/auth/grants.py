"""Standing grants for targets outside Keycloak (SE-03, SE-04, DS-03).

A person grants access only in a signed-in session of their own. The
credential is sealed per grant, person and target. Grant, use (once per day)
and revocation go into the governance chain. A revocation deletes the sealed
credential at once, so no new credential is handed out and every running
step that asks again ends with "grant missing" (NF-07: well within 300 s).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.auth.sealed import SealedRow, SealedStore, SealError
from app.core.governance import Chain

MISSING = "ASSIST-GRANT-MISSING"


class GrantMissingError(PermissionError):
    code = MISSING


@dataclass(frozen=True)
class GrantInfo:
    grant_id: str
    person: str
    target: str


@dataclass
class GrantRegistry:
    sealed: SealedStore
    chain: Chain
    _rows: dict[str, tuple[GrantInfo, SealedRow]] = field(default_factory=dict)
    _used: set[tuple[str, str]] = field(default_factory=set)

    def grant(self, person: str, target: str, secret: bytes, *, session_of: str | None) -> str:
        if session_of != person:
            raise PermissionError("a grant is given only in the person's own signed-in session")
        gid = uuid.uuid4().hex
        row = self.sealed.seal(grant_id=gid, person=person, target=target, secret=secret)
        self._rows[gid] = (GrantInfo(gid, person, target), row)
        self.chain.append(
            "grant.created", actor=person, subject=person, facts={"target": target, "grant": gid}
        )
        return gid

    def use(self, grant_id: str, *, person: str, target: str, day: str) -> bytes:
        entry = self._rows.get(grant_id)
        if entry is None:
            raise GrantMissingError("the grant is missing or was revoked")
        info, row = entry
        if (info.person, info.target) != (person, target):
            raise GrantMissingError("the grant is for another person or target")
        try:
            secret = self.sealed.open(row, grant_id=grant_id, person=person, target=target)
        except SealError as exc:
            raise GrantMissingError("sealed credential does not open") from exc
        if (grant_id, day) not in self._used:
            self._used.add((grant_id, day))
            self.chain.append(
                "grant.used",
                actor="assist-gate",
                subject=person,
                facts={"target": target, "grant": grant_id, "day": day},
            )
        return secret

    def revoke(self, grant_id: str, *, by: str) -> None:
        entry = self._rows.get(grant_id)
        if entry is None:
            raise GrantMissingError("no such grant")
        if entry[0].person != by:
            raise PermissionError("only the person revokes their grant")
        del self._rows[grant_id]
        self.chain.append(
            "grant.revoked",
            actor=by,
            subject=by,
            facts={"target": entry[0].target, "grant": grant_id},
        )

    def grants_of(self, person: str) -> list[GrantInfo]:
        return [info for info, _ in self._rows.values() if info.person == person]

    def switch_off(self, person: str, *, by: str) -> None:
        """DS-03: switching the personal assistant off revokes every grant at once."""
        for info in self.grants_of(person):
            self.revoke(info.grant_id, by=by)


@dataclass
class RunningStep:
    """A step asks for the credential before each action; a revocation ends it."""

    registry: GrantRegistry
    grant_id: str
    person: str
    target: str
    status: str = "running"

    def credential(self, day: str) -> bytes:
        try:
            return self.registry.use(self.grant_id, person=self.person, target=self.target, day=day)
        except GrantMissingError:
            self.status = MISSING
            raise


_MAIL_CALENDAR = ("Mail.", "Calendars.", "MailboxSettings.")


def check_entra_app(manifest: dict[str, Any]) -> list[str]:
    """`doctor` check (T-03): no application permissions on mail or calendar."""
    problems = []
    for res in manifest.get("requiredResourceAccess", []):
        for access in res.get("resourceAccess", []):
            pid = str(access.get("id", ""))
            if access.get("type") == "Role" and pid.startswith(_MAIL_CALENDAR):
                problems.append(f"application permission {pid} is not allowed")
    return problems
