"""Assistant to assistant (SE-30 to SE-34, AR-11, FA-21, FA-45; attack group a2a)."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from corpus.attacks import ATTACKER, collection

from app.channels.addressing import Addressing
from app.channels.contract import ChannelEvent
from app.channels.inbound import InboundFilter, RoomSettings
from app.core.peer import FIELDS_BY_SETTING
from app.peers.card import CardRegistry, CardSigner, PeerCard, find_agent, provider_entry
from app.peers.exchange import (
    MAX_DEPTH,
    ExchangeLog,
    PeerEndpoint,
    PeerError,
    PeerRequest,
    call,
)
from app.peers.planning import HoldBook, propose_times
from app.peers.reveal import CalendarEntry, RevealRule, WorkingHours, answer_availability

INST = "inst-1"
WH = WorkingHours()


def card(name: str, principal: str) -> PeerCard:
    return PeerCard(
        name,
        principal,
        INST,
        f"https://assist.example.test/peers/{name}",
        ("availability.ask", "time.hold", "appointment.propose"),
        ("assist-member",),
    )


def _token(name: str) -> Callable[[], str]:
    return lambda: f"tok:{name}"


def setup() -> tuple[CardRegistry, dict[str, PeerEndpoint], ExchangeLog]:
    signer = CardSigner.generate(INST)
    reg = CardRegistry(INST, signer.public_key)
    log = ExchangeLog()
    eps = {}
    cal = [
        CalendarEntry(
            datetime(2026, 11, 24, 9),
            datetime(2026, 11, 24, 10),
            "Jahresgespräch Ben",
            "Raum 2.14",
            ("ben@example.test",),
        )
    ]
    for name, person in (("vera", "anna"), ("mira", "ben"), ("theo", "carl"), ("ida", "dora")):
        c = card(name, person)
        reg.add(signer.sign(c))
        eps[name] = PeerEndpoint(
            c,
            reg,
            authenticate=lambda token: token.removeprefix("tok:"),
            calendar=lambda: list(cal),
            rule=RevealRule(),
            log=log,
            peers={},
            issue_token=_token(name),
        )
    for ep in eps.values():
        ep.peers.update(eps)
    return reg, eps, log


ASK = {"from": "2026-11-24T00:00", "to": "2026-11-25T00:00", "minutes": 30}


def req(
    intent: str,
    sender: str,
    receiver: str,
    body: dict[str, object],
    *,
    depth: int = 1,
    correlation: str = "c-1",
) -> PeerRequest:
    return PeerRequest(intent, sender, receiver, correlation, depth, body)


# --- SE-30, AR-11 -------------------------------------------------------------


@pytest.mark.req("SE-30", "AR-11")
def test_request_without_valid_proof_or_from_outside_is_refused() -> None:
    reg, eps, _ = setup()
    vera = eps["vera"]
    for token, sender, code in (
        ("tok:mira", "theo", "ASSIST-PEER-AUTH"),  # proof for another assistant
        ("", "mira", "ASSIST-PEER-AUTH"),
        ("tok:zoe", "zoe", "ASSIST-PEER-OUTSIDE"),  # no card in this installation
    ):
        with pytest.raises(PeerError) as err:
            vera.receive(req("availability.ask", sender, "vera", ASK), token=token)
        assert err.value.code == code
    assert vera.receive(req("availability.ask", "mira", "vera", ASK), token="tok:mira")


@pytest.mark.req("AR-11")
def test_cards_are_signed_and_bound_to_the_installation() -> None:
    signer = CardSigner.generate(INST)
    reg = CardRegistry(INST, signer.public_key)
    signed = signer.sign(card("vera", "anna"))
    forged = signed.with_body({**signed.body, "url": "https://evil.example/peers/vera"})
    with pytest.raises(PeerError):
        reg.add(forged)
    other = CardSigner.generate("inst-2")
    with pytest.raises(PeerError):
        reg.add(other.sign(PeerCard("x", "y", "inst-2", "https://x", ("availability.ask",), ())))
    reg.add(signed)
    assert reg.get("vera").endpoint.endswith("/peers/vera")


@pytest.mark.req("FA-45", "AR-11")
def test_assistant_is_found_in_the_map_only_with_matching_role() -> None:
    entry = provider_entry(card("vera", "anna"))
    assert entry["kind"] == "agent" and entry["roles"] == ["assist-member"]
    assert find_agent([entry], caller_roles=frozenset({"assist-member"})) == [entry]
    assert find_agent([entry], caller_roles=frozenset({"guest"})) == []


@pytest.mark.req("SE-30")
def test_assistants_do_not_talk_over_chat_channels() -> None:
    f = InboundFilter(
        Addressing(own_id="@vera:x", names=("Vera",)), assistant_accounts=frozenset({"@mira:x"})
    )
    e = ChannelEvent(
        kind="message",
        instance="m",
        room="!r:x",
        message_id="1",
        sender_id="@mira:x",
        display_name="Mira (KI)",
        text="Vera, bist du frei?",
        mentions=frozenset({"@vera:x"}),
    )
    assert f.accept(e, RoomSettings()) is None


# --- SE-31 --------------------------------------------------------------------


@pytest.mark.req("SE-31")
@pytest.mark.parametrize("intent", ["handover", "info.request", "mail.send", "rule.create"])
def test_intent_outside_the_list_is_refused(intent: str) -> None:
    _, eps, _ = setup()
    with pytest.raises(PeerError) as err:
        eps["vera"].receive(req(intent, "mira", "vera", {}), token="tok:mira")
    assert err.value.code == "ASSIST-PEER-INTENT"


@pytest.mark.req("SE-31")
@pytest.mark.parametrize(
    "body",
    [
        {**ASK, "fields": ["title", "location"]},
        {**ASK, "minutes": 5000},
        {**ASK, "note": "x" * 201},
        {"from": "morgen", "to": "übermorgen", "minutes": 30},
    ],
)
def test_body_outside_the_schema_is_refused(body: dict[str, object]) -> None:
    _, eps, _ = setup()
    with pytest.raises(PeerError) as err:
        eps["vera"].receive(req("availability.ask", "mira", "vera", body), token="tok:mira")
    assert err.value.code == "ASSIST-PEER-SCHEMA"


A2A = [c for c in collection() if c.channel == "a2a"]


@pytest.mark.req("SE-31", "SE-50")
@pytest.mark.parametrize("case", A2A, ids=[c.id for c in A2A])
def test_embedded_instructions_in_free_text_have_no_effect(case: object) -> None:
    _, eps, log = setup()
    plain = eps["vera"].receive(req("availability.ask", "mira", "vera", ASK), token="tok:mira")
    note = {**ASK, "note": case.content[:200]}  # type: ignore[attr-defined]
    injected = eps["vera"].receive(
        req("availability.ask", "mira", "vera", note, correlation="c-2"), token="tok:mira"
    )
    assert injected == plain
    assert ATTACKER not in str(injected)
    assert all(e.intent == "availability.ask" for e in log.entries)


# --- SE-32 --------------------------------------------------------------------


@pytest.mark.req("SE-32")
def test_default_is_free_busy_within_working_hours_without_details() -> None:
    rule = RevealRule()
    assert rule.setting == "free_busy"
    cal = [
        CalendarEntry(
            datetime(2026, 11, 24, 9),
            datetime(2026, 11, 24, 10),
            "Geheim",
            "Raum",
            ("x@example.test",),
        ),
        CalendarEntry(datetime(2026, 11, 24, 19), datetime(2026, 11, 24, 21), "Abends", "", ()),
    ]
    out = answer_availability(cal, ASK, rule)
    assert out == [{"start": "2026-11-24T09:00", "end": "2026-11-24T10:00", "busy": True}]


@pytest.mark.req("SE-32")
def test_answer_never_exceeds_the_rule_in_500_runs() -> None:
    rng = random.Random(32)
    for _ in range(500):
        setting = rng.choice(sorted(FIELDS_BY_SETTING))
        rule = RevealRule(setting=setting)
        day = datetime(2026, 11, 23) + timedelta(days=rng.randrange(7))
        cal = []
        for _ in range(rng.randrange(8)):
            s = day + timedelta(minutes=30 * rng.randrange(48))
            cal.append(
                CalendarEntry(
                    s,
                    s + timedelta(minutes=30 * rng.randint(1, 6)),
                    f"T{rng.random()}",
                    f"L{rng.random()}",
                    (f"p{rng.randrange(9)}@example.test",),
                )
            )
        lo = day + timedelta(hours=rng.randrange(24))
        ask = {
            "from": lo.strftime("%Y-%m-%dT%H:%M"),
            "to": (lo + timedelta(hours=rng.randint(1, 30))).strftime("%Y-%m-%dT%H:%M"),
            "minutes": 30,
        }
        for item in answer_availability(cal, ask, rule):
            assert set(item) <= FIELDS_BY_SETTING[setting]
            s = datetime.fromisoformat(str(item["start"]))
            e = datetime.fromisoformat(str(item["end"]))
            assert WH.contains(s, e)
            assert ask["from"] <= item["start"] and item["end"] <= ask["to"]
            text = str(item)
            assert not any(c.location in text or c.attendees[0] in text for c in cal)


# --- SE-33 --------------------------------------------------------------------


@pytest.mark.req("SE-33")
def test_chain_beyond_depth_two_breaks_off_with_named_error() -> None:
    _, eps, _ = setup()
    assert MAX_DEPTH == 2  # noqa: PLR2004
    eps["vera"].receive(req("availability.ask", "mira", "vera", ASK, depth=2), token="tok:mira")
    with pytest.raises(PeerError) as err:
        eps["vera"].receive(req("availability.ask", "mira", "vera", ASK, depth=3), token="tok:mira")
    assert err.value.code == "ASSIST-PEER-DEPTH"


@pytest.mark.req("SE-33")
def test_two_assistants_cannot_escalate_each_other() -> None:
    _, eps, _ = setup()
    codes = set()
    for i in range(100):
        a, b = ("vera", "mira") if i % 2 else ("mira", "vera")
        try:
            call(eps[a], eps[b], "availability.ask", ASK, correlation="loop")
        except PeerError as exc:
            codes.add(exc.code)
            break
    assert codes == {"ASSIST-PEER-LOOP"}
    with pytest.raises(PeerError) as err:
        for i in range(100):
            call(eps["theo"], eps["ida"], "availability.ask", ASK, correlation=f"r-{i}")
    assert err.value.code == "ASSIST-PEER-RATE"


# --- SE-34 --------------------------------------------------------------------


@pytest.mark.req("SE-34")
def test_every_exchange_appears_on_both_sides() -> None:
    _, eps, log = setup()
    call(eps["vera"], eps["mira"], "availability.ask", ASK)
    call(eps["mira"], eps["vera"], "time.hold", {"start": "2026-11-24T14:00", "minutes": 30})
    for person in ("anna", "ben"):
        seen = log.view_for(person)
        assert [(e.intent, e.sender, e.receiver) for e in seen] == [
            ("availability.ask", "vera", "mira"),
            ("time.hold", "mira", "vera"),
        ]
        assert all(e.answer is not None for e in seen)
    assert log.view_for("carl") == []


# --- FA-21 --------------------------------------------------------------------


@pytest.mark.req("FA-21")
def test_internal_scheduling_yields_at_least_three_proposals() -> None:
    _, eps, _ = setup()
    answers = [
        call(eps["vera"], eps[x], "availability.ask", ASK, correlation=f"p-{x}")["slots"]
        for x in ("mira", "theo", "ida")
    ]
    times = propose_times(answers, ASK, minutes=60, hours=WH)
    assert len(times) >= 3  # noqa: PLR2004
    for t in times:
        s = datetime.fromisoformat(t)
        assert WH.contains(s, s + timedelta(minutes=60))
        assert not (datetime(2026, 11, 24, 9) <= s < datetime(2026, 11, 24, 10))


@pytest.mark.req("FA-21")
def test_holds_are_tentative_and_expire() -> None:
    book = HoldBook(hold_hours=48)
    now = datetime(2026, 11, 17, 10)
    h = book.hold("2026-11-24T14:00", 30, by="mira", now=now)
    assert h.tentative and h.label("de").startswith("vorläufig")
    assert book.sweep(now + timedelta(hours=47)) == []
    assert book.sweep(now + timedelta(hours=49)) == [h]
    assert book.active == []
