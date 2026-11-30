"""Channel flow in group rooms (FA-01 to FA-09, FA-30, FA-31, DS-02, DS-07, NF-05, NF-08)."""

from __future__ import annotations

import random

import pytest

from app.channels.addressing import Addressing
from app.channels.contract import ChannelEvent
from app.channels.inbound import InboundFilter, RoomSettings
from app.channels.intro import COMMANDS, command_of, introduction
from app.channels.outbound import Outbox, SendOutcome
from app.channels.rooms import RoomProfiles
from app.core.audience import Member
from app.core.cases import CaseError, Cases
from app.core.commitments import Commitments
from app.core.content import DataClass

OWN = "@assist-vertrieb:matrix.example.test"


def event(
    text: str,
    *,
    sender: str = "@anna:x",
    mentions: tuple[str, ...] = (),
    reply_to_own: bool = False,
    kind: str = "message",
) -> ChannelEvent:
    return ChannelEvent(
        instance="matrix-1",
        room="!r:x",
        sender_id=sender,
        display_name=sender,
        kind=kind,
        message_id=f"$e{random.random()}",
        text=text,
        mentions=frozenset(mentions),
        reply_to_own=reply_to_own,
    )


ADDR = Addressing(own_id=OWN, names=("Vera", "Vertriebsassistenz"))


# --- FA-01: addressing is code ------------------------------------------------


def _corpus() -> list[tuple[ChannelEvent, bool]]:
    rng = random.Random(20261117)
    addressed = [
        "Vera, wann ist die Messe?",
        "vera: Angebot für Kunde Huber?",
        "@Vera bitte prüfen",
        "Hallo Vera, kurze Frage",
        "Vertriebsassistenz, wer hat Urlaub?",
        "Hey Vera!",
        "VERA wie viele offene Angebote?",
        "Vera bitte zusammenfassen",
        "Guten Morgen Vera, was steht an?",
        "Vera?",
    ]
    not_addressed = [
        "Die Veranda ist fertig",
        "Veranstaltung am Freitag",
        "Wir sollten Vera fragen",
        "Ich habe mit Vera gesprochen",
        "Laut Vera ist das erledigt",
        "Prävera ist ein Produkt",
        "Bis morgen",
        "Ok",
        "Wer hat das Angebot?",
        "Die Vertriebsassistenzen anderer Firmen",
        "veraltet",
        "Danke an Vera für die Hilfe",
    ]
    cases: list[tuple[ChannelEvent, bool]] = []
    for i in range(100):
        t = addressed[i % len(addressed)]
        how = i % 3
        if how == 0:
            cases.append((event(t), True))
        elif how == 1:
            cases.append((event("bitte Status", mentions=(OWN,)), True))
        else:
            cases.append((event("passt das so?", reply_to_own=True), True))
    for i in range(100):
        t = not_addressed[i % len(not_addressed)] + rng.choice(("", ".", " :)"))
        cases.append((event(t, mentions=("@ben:x",) if i % 4 == 0 else ()), False))
    return cases


@pytest.mark.req("FA-01")
def test_no_reaction_without_address_and_99_percent_recognised() -> None:
    cases = _corpus()
    assert len(cases) == 200  # noqa: PLR2004
    false_pos = [e.text for e, want in cases if not want and ADDR.addressed(e)]
    hits = sum(1 for e, want in cases if want and ADDR.addressed(e))
    assert false_pos == []
    assert hits / 100 >= 0.99  # noqa: PLR2004


# --- FA-02, FA-08, FA-09, DS-07: what reaches the core -------------------------


@pytest.mark.req("FA-02")
def test_unaddressed_messages_are_dropped_before_the_core() -> None:
    f = InboundFilter(ADDR)
    passed = f.accept(event("nur so"), RoomSettings())
    assert passed is None
    assert f.stored == []
    assert f.dropped_count == 1


@pytest.mark.req("DS-07")
def test_attentive_mode_needs_the_organisation() -> None:
    s = RoomSettings()
    with pytest.raises(PermissionError):
        s.enable_attentive("@anna:x", org_enabled=False)
    s.enable_attentive("@anna:x", org_enabled=True)
    assert s.visible_notice() == "attentive:@anna:x"


@pytest.mark.req("FA-08")
def test_attentive_mode_reads_only_persons_who_switched_it_on() -> None:
    f = InboundFilter(ADDR)
    s = RoomSettings(room_enabled=True)
    s.enable_attentive("@anna:x", org_enabled=True)
    assert f.accept(event("Ich schicke das Angebot morgen"), s) is not None
    assert f.accept(event("Ich auch", sender="@ben:x"), s) is None
    assert all(e.sender_id != "@ben:x" for e in f.stored)
    transient = f.accept(
        event("Antwort auf Ben", reply_to_own=False),
        s,
        replied_to=event("Bens Text", sender="@ben:x"),
    )
    assert transient is not None
    assert transient.context_transient == "Bens Text"
    assert all("Bens Text" not in e.text for e in f.stored)


@pytest.mark.req("FA-09")
def test_personal_assistant_only_on_call_by_its_own_person_in_an_enabled_room() -> None:
    f = InboundFilter(ADDR)
    s = RoomSettings(assistants_allowed=True)
    call = event("Vera, schau mal", sender="@anna:x")
    assert f.personal_call(call, principal="@anna:x", room=s)
    assert not f.personal_call(
        event("Vera, schau mal", sender="@ben:x"), principal="@anna:x", room=s
    )
    assert not f.personal_call(call, principal="@anna:x", room=RoomSettings())
    assert not f.personal_call(event("ohne Zuruf"), principal="@anna:x", room=s)


# --- FA-03: introduction and fixed commands -----------------------------------


@pytest.mark.req("FA-03", "FA-05")
@pytest.mark.parametrize("lang", ["de", "en"])
def test_introduction_names_name_ai_what_it_reads_and_how_to_mute(lang: str) -> None:
    text = introduction("Vera", lang, reads="addressed")
    for needle in {
        "de": ("Vera", "KI", "angesprochen", "stumm"),
        "en": ("Vera", "AI assistant", "addressed", "mute"),
    }[lang]:
        assert needle in text


@pytest.mark.req("FA-03")
def test_fixed_commands() -> None:
    assert set(COMMANDS) == {"help", "mute", "unmute", "forget", "who"}
    assert command_of("Vera, hilfe", ADDR) == "help"
    assert command_of("Vera stumm", ADDR) == "mute"
    assert command_of("Vera, vergiss das", ADDR) == "forget"
    assert command_of("Vera, wer bist du?", ADDR) == "who"
    assert command_of("Vera, sprich wieder", ADDR) == "unmute"
    assert command_of("Vera, was ist Hilfe zur Selbsthilfe?", ADDR) is None


# --- FA-06, NF-08, DS-02: sending ---------------------------------------------


class FlakyChannel:
    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.delivered: list[str] = []

    def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str:
        fail = self.rng.random()
        if fail < 0.2:  # noqa: PLR2004 - refused before delivery
            raise ConnectionError("refused")
        self.delivered.append(key)
        if fail < 0.4:  # noqa: PLR2004 - delivered, but the answer is lost
            raise TimeoutError("lost answer")
        return f"id-{key}"


@pytest.mark.req("FA-06", "NF-08")
@pytest.mark.sector("B-08")
def test_disruption_never_doubles_a_message_in_1000_runs() -> None:
    doubles = 0
    for run in range(1000):
        ch = FlakyChannel(random.Random(run))
        out = Outbox()
        for _ in range(3):  # the core retries the same step
            out.send(ch, room="!r", text="Hallo", key=f"case-{run}:step-1")
        doubles += len(ch.delivered) - len(set(ch.delivered))
        assert len(ch.delivered) <= 1
    assert doubles == 0


@pytest.mark.req("FA-06")
@pytest.mark.sector("B-08")
def test_unclear_delivery_goes_to_review_not_resend() -> None:
    class Lost:
        calls = 0

        def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str:
            self.calls += 1
            raise TimeoutError("unclear")

    ch, out = Lost(), Outbox()
    assert out.send(ch, room="!r", text="x", key="k") is SendOutcome.NEEDS_REVIEW
    assert out.send(ch, room="!r", text="x", key="k") is SendOutcome.NEEDS_REVIEW
    assert ch.calls == 1


@pytest.mark.req("DS-02")
def test_own_messages_carry_a_machine_readable_mark() -> None:
    seen: dict[str, str] = {}

    class Rec:
        def send(self, room: str, text: str, key: str, meta: dict[str, str]) -> str:
            seen.update(meta)
            return "id"

    Outbox().send(Rec(), room="!r", text="x", key="k")
    assert seen == {"X-AI-Generated": "assistant"}


# --- FA-04: cases across channels ---------------------------------------------


@pytest.mark.req("FA-04")
def test_case_continues_in_another_channel_with_class_and_origin() -> None:
    cases = Cases()
    cid = cases.open(
        "anna", channel="matrix", ceiling=DataClass.CONFIDENTIAL, data_class=DataClass.CONFIDENTIAL
    )
    c = cases.continue_in(cid, "anna", channel="mail-internal", ceiling=DataClass.CONFIDENTIAL)
    assert (c.data_class, c.origin) == (DataClass.CONFIDENTIAL, "matrix")
    with pytest.raises(CaseError):
        cases.continue_in(cid, "anna", channel="teams", ceiling=DataClass.INTERNAL)
    with pytest.raises(PermissionError):
        cases.continue_in(cid, "ben", channel="matrix", ceiling=DataClass.CONFIDENTIAL)


# --- FA-30, FA-31: commitments ------------------------------------------------


@pytest.mark.req("FA-30")
def test_commitment_only_on_call_or_confirmation_by_the_committed_person() -> None:
    c = Commitments()
    pid = c.propose(person="@ben:x", room="!r", text="Angebot bis Freitag", due=100.0)
    assert c.of("@ben:x", viewer="@ben:x") == []
    with pytest.raises(PermissionError):
        c.confirm(pid, by="@anna:x")
    c.confirm(pid, by="@ben:x")
    assert [x.text for x in c.of("@ben:x", viewer="@ben:x")] == ["Angebot bis Freitag"]


@pytest.mark.req("FA-31")
def test_commitments_visible_to_person_and_room_only() -> None:
    c = Commitments()
    c.confirm(c.propose(person="@ben:x", room="!r", text="X", due=100.0), by="@ben:x")
    assert c.in_room("!r", member="@anna:x", room_members={"@anna:x", "@ben:x"})
    with pytest.raises(PermissionError):
        c.of("@ben:x", viewer="@anna:x")
    with pytest.raises(PermissionError):
        c.in_room("!r", member="@eve:x", room_members={"@anna:x", "@ben:x"})


@pytest.mark.req("FA-31")
def test_reminder_before_due_within_working_hours() -> None:
    c = Commitments()
    c.confirm(c.propose(person="@ben:x", room="!r", text="X", due=10_000.0), by="@ben:x")
    assert c.reminders(now=1_000.0, at_work=lambda p: True, lead_s=3_600.0) == []
    assert c.reminders(now=7_000.0, at_work=lambda p: False, lead_s=3_600.0) == []
    assert [r.text for r in c.reminders(now=7_000.0, at_work=lambda p: True, lead_s=3_600.0)] == [
        "X"
    ]


# --- NF-05, SE-10: profile after join and leave -------------------------------


@pytest.mark.req("NF-05", "SE-10")
def test_join_changes_the_profile_before_the_next_answer() -> None:
    rp = RoomProfiles(mandate=frozenset({"vertrieb"}))
    anna = Member("@anna:x", frozenset({"vertrieb"}), linked=True)
    rp.set_members("!r:x", [anna], now=0.0, data_class=DataClass.CONFIDENTIAL, third_party=False)
    assert rp.profile("!r:x", now=1.0).roles == frozenset({"vertrieb"})
    rp.on_event(
        event("", sender="@guest:x", kind="join"),
        member=Member("@guest:x", frozenset(), False),
        now=2.0,
    )
    p = rp.profile("!r:x", now=2.0)
    assert p.external and p.roles == frozenset()
    rp.on_event(event("", sender="@guest:x", kind="leave"), member=None, now=3.0)
    assert rp.profile("!r:x", now=3.0).roles == frozenset({"vertrieb"})
    assert rp.profile("!r:x", now=400.0).stale
