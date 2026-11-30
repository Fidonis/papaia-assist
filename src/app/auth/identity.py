"""Sender identity per channel (SE-06).

A sender counts as a person of the organisation only if its stable channel
account is linked to a Keycloak account. Links arise only from a confirmation
in a signed-in session (or a federated tenant directory). Display names never
link. Every link is a governance event.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ChannelAccount:
    channel: str
    account: str
    display_name: str | None = field(default=None, compare=False)

    @property
    def key(self) -> tuple[str, str]:
        return (self.channel, self.account)


@dataclass(frozen=True)
class GovernanceEvent:
    kind: str
    subject: str
    detail: dict[str, str]
    at: float


@dataclass(frozen=True)
class Identity:
    external: bool
    person: str | None


class LinkRegistry:
    def __init__(self) -> None:
        self._links: dict[tuple[str, str], str] = {}

    def link(
        self, account: ChannelAccount, *, person: str, confirmed_in_session: bool
    ) -> GovernanceEvent:
        if not confirmed_in_session:
            raise PermissionError("a link needs a confirmation in a signed-in session")
        self._links[account.key] = person
        return GovernanceEvent(
            kind="link.created",
            subject=person,
            detail={"channel": account.channel, "account": account.account},
            at=time.time(),
        )

    def unlink(self, account: ChannelAccount) -> GovernanceEvent | None:
        person = self._links.pop(account.key, None)
        if person is None:
            return None
        return GovernanceEvent(
            "link.removed",
            person,
            {"channel": account.channel, "account": account.account},
            time.time(),
        )

    def person_for(self, account: ChannelAccount) -> str | None:
        return self._links.get(account.key)


def sender_identity(registry: LinkRegistry, account: ChannelAccount) -> Identity:
    person = registry.person_for(account)
    return Identity(external=person is None, person=person)
