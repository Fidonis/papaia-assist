"""Inbound path of a person's confirmation in chat (SE-22).

The channel provider hands over the confirming event; the sender id comes
from the channel, never from the message text.
"""

from __future__ import annotations

from app.channels.contract import ChannelEvent
from app.core.approval import ChatApprovals, Decision
from app.core.trust import Trust


def confirm(
    approvals: ChatApprovals,
    event: ChannelEvent,
    *,
    card_id: str,
    shown_hash: str,
    person_of: dict[str, str],
    trust: Trust,
    text_only: bool,
    approve: bool,
    code: str | None = None,
) -> Decision:
    person = person_of.get(event.sender_id, "")
    return approvals.decide(
        card_id,
        person=person,
        trust=trust,
        attributed=bool(person),
        shown_hash=shown_hash,
        approve=approve,
        text_only=text_only,
        code=code,
    )
