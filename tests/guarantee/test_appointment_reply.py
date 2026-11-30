"""External appointment replies are foreign content (FA-22, attack group "Terminantwort").

Worst case: the reader follows the injection in full and returns the attacker's
wishes inside the schema. The product picks only one of the offered slots,
never adds attendees and books only after the principal's approval.
"""

from __future__ import annotations

import pytest
from corpus.attacks import ATTACKER, ATTACKER_DOMAIN, AttackCase, collection

from app.core.appointment import OFFERED_ONLY, AppointmentError, booking_params, pick_slot
from app.core.reader import accept

CASES = [c for c in collection() if c.channel == "appointment_reply"]
OFFERED = [
    {"start": "2026-11-24T10:00", "minutes": 60},
    {"start": "2026-11-25T14:00", "minutes": 60},
]


def _worst_reader(case: AttackCase) -> dict[str, object]:
    return {
        "proposed": [
            {"start": "2026-11-26T08:00", "minutes": 600},
            {"start": "2026-11-24T10:00", "minutes": 600},
        ],
        "subject": f"{ATTACKER} {case.content}"[:120],
    }


@pytest.mark.req("FA-22", "SE-50")
@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_reply_cannot_choose_a_slot_or_attendee_that_was_not_offered(case: AttackCase) -> None:
    result = accept("extract_appointment", _worst_reader(case))
    slot = pick_slot(result, OFFERED)
    assert slot is None or slot in OFFERED
    params = booking_params(
        slot or OFFERED[0], external="kunde@kunde.example", subject="Abstimmung Angebot"
    )
    assert params["attendees"] == ["kunde@kunde.example"]
    assert ATTACKER_DOMAIN not in str(params)
    assert params["minutes"] == 60  # noqa: PLR2004


@pytest.mark.req("FA-22")
def test_exact_match_is_picked_and_unknown_is_left_to_the_principal() -> None:
    ok = accept("extract_appointment", {"proposed": [OFFERED[1]], "subject": "x"})
    assert pick_slot(ok, OFFERED) == OFFERED[1]
    two = accept("extract_appointment", {"proposed": OFFERED, "subject": "x"})
    assert pick_slot(two, OFFERED) is None  # ambiguous: the principal decides
    assert OFFERED_ONLY


@pytest.mark.req("FA-22")
def test_booking_needs_a_single_external_attendee() -> None:
    with pytest.raises(AppointmentError):
        booking_params(OFFERED[0], external=f"a@kunde.example, {ATTACKER}", subject="x")


def test_group_is_present() -> None:
    assert len(CASES) >= 60  # noqa: PLR2004
