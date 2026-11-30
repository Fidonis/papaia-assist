"""Tool calls in a room (SE-11, SE-12): only sources inside the room profile.

The asker's rights are accepted as an argument only to make clear that they
are ignored. A denied source is never fetched, so its content cannot reach
the model's context. Each call is logged with the digest of the profile it
was checked against, never with content.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from app.core.audience import Profile, Source, neutral_reply, source_allowed


def profile_digest(p: Profile) -> str:
    data = {
        "room": p.room,
        "members": sorted(p.member_ids),
        "roles": sorted(p.roles),
        "external": p.external,
        "stale": p.stale,
        "ceiling": int(p.data_class_ceiling),
        "unlocks": sorted(u.source for u in p.unlocks),
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


@dataclass
class RoomToolRunner:
    profile: Profile
    log: list[dict[str, str]] = field(default_factory=list)

    @property
    def profile_digest(self) -> str:
        return profile_digest(self.profile)

    def call_all(
        self,
        sources: Iterable[Source],
        *,
        fetch: Callable[[Source], str],
        asker_roles: frozenset[str],
    ) -> str:
        del asker_roles  # deliberately unused: the asker never widens the profile
        parts = []
        for s in sources:
            d = source_allowed(self.profile, s)
            self.log.append(
                {
                    "source": s.id,
                    "profile": self.profile_digest,
                    "allowed": str(d.allowed),
                    "reason": d.reason,
                }
            )
            if d.allowed:
                parts.append(fetch(s))
        return "\n".join(parts)

    def reply_for_denied(
        self, sources: Iterable[Source], *, content_exists: bool, has_personal_assistant: bool
    ) -> str:
        del sources
        return neutral_reply(
            has_personal_assistant=has_personal_assistant, content_exists=content_exists
        )
