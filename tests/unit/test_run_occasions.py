"""Reminders on the end of a Flow run (F-ASS-13, F-ASS-26; ASS-15-A4).

"Sag mir Bescheid, wenn der Lauf X fertig ist" is a rule that waits for the
signed notice of Flow that names the run and says it ended. Flow here is the
stand-in of its sender; the notice is parsed by the code that takes it at
`/hooks/flow`. When it comes, the rule falls due once and the delivery follows
the person's preference like every reminder: exactly one reminder in the
preferred channel, with the reference to the run.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from standins import flow_notify
from unit.test_delivery import SETTINGS, FixedPrefs, Outbox, _doc

from app.channels.web import MemoryWebChat
from app.core import reminders as rem
from app.core import run_occasions as runs
from app.core.delivery import Delivery, MemoryAddresses, Ref
from app.core.flow_notice import parse
from app.core.reminders import Job, MemoryReminders, Outcome, Question, ReminderError, deliver

BERLIN = ZoneInfo("Europe/Berlin")
START = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
ANNA = "7f6c1a52-0d6e-4f0e-9d51-0c1f1f0a7b11"
BEN = "0b9d6c1e-52aa-4c59-8f0e-2f6a9d3c1e77"
RUN = Ref("flow.runs", "run", "4711")


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


async def _free(owner: str) -> bool:
    del owner
    return False


class Links:
    """The check at delivery: the run is open to the person it was reported to."""

    async def link(self, person: str, ref: Ref) -> str | None:
        del person
        return f"https://flow.example.org/runs/{ref.resource_id}"


class World:
    def __init__(self, doc: dict[str, Any] | None = None) -> None:
        self.store, self.chat, self.outbox = MemoryReminders(), MemoryWebChat(), Outbox()
        self.delivery = Delivery(
            prefs=FixedPrefs(doc),
            mailer=self.outbox,
            addresses=MemoryAddresses({ANNA: "anna@example.org"}),
            mail=SETTINGS,
            refs=Links(),
        )

    def watch(self, owner: str = ANNA, run: object = 4711) -> str:
        card = runs.propose("Angebot nachfassen", run, lang="de")
        assert isinstance(card, runs.RunCard), card
        return _run(runs.create(self.store, owner, card, now=START, zone=BERLIN)).id

    def notice(self, delivery: int, person: str = ANNA, **fields: Any) -> list[str]:
        """Flow hands in one notice; the reminders it made due."""
        envelope = flow_notify.event(delivery, person, "Ablauf offer abgeschlossen", **fields)
        notice = parse(envelope, console=flow_notify.CONSOLE)
        return _run(runs.notice_arrived(self.store, notice, now=START + timedelta(hours=1)))

    def tick(self, at: datetime) -> list[Outcome]:
        outcomes: list[Outcome] = []

        async def send(job: Job) -> bool:
            outcome = await deliver(
                self.store, self.chat, job, now=at, stopped=_free, delivery=self.delivery
            )
            outcomes.append(outcome)
            return outcome not in ("early", "stopped")

        _run(self.store.fire_due(at, send))
        return outcomes

    def lines(self, owner: str = ANNA) -> list[str]:
        return [ln.text for ln in _run(self.chat.lines(owner))]


AFTER = START + timedelta(hours=1, seconds=15)


# --- the run as it comes in the notice -------------------------------------------------


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    ("value", "run"),
    [(4711, "4711"), ("4711", "4711"), (2**63 - 1, str(2**63 - 1))],
)
def test_a_notice_names_its_run_by_a_positive_number(value: object, run: str) -> None:
    envelope = flow_notify.event(1, ANNA, "x", kind="completed")
    envelope["data"]["run"] = value
    assert parse(envelope, console=flow_notify.CONSOLE).run == run


@pytest.mark.req("FA-61")
@pytest.mark.parametrize("value", [0, -1, True, 2**63, "", "04711", "47 11", "1e3", 1.0, None, [1]])
def test_a_run_that_is_no_positive_number_is_none(value: object) -> None:
    envelope = flow_notify.event(1, ANNA, "x", kind="completed")
    envelope["data"]["run"] = value
    notice = parse(envelope, console=flow_notify.CONSOLE)
    # The notice itself is still shown; it names no run a rule could wait for.
    assert notice.run == "" and notice.title == "x"


# --- the rule -------------------------------------------------------------------------


@pytest.mark.req("FA-61")
def test_the_card_shows_the_condition_before_saving() -> None:
    card = runs.propose("Angebot nachfassen", 4711, lang="de")
    assert isinstance(card, runs.RunCard)
    shown = card.as_dict("de")
    assert shown["condition"] == "Wenn der Lauf 4711 in Flow beendet ist"
    assert shown["trigger"] == "anlass" and shown["mode"] == "einmalig"
    assert shown["structure"] == {"run": "4711"} and "id" not in shown
    assert runs.propose("x", 4711, lang="en").as_dict("en")["condition"] == (  # type: ignore[union-attr]
        "When the run 4711 in Flow has ended"
    )


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    ("text", "run", "code"),
    [
        (" ", 4711, "ASSIST-REMINDER-TEXT"),
        ("x", 0, "ASSIST-OCCASION-RUN"),
        ("x", "abc", "ASSIST-OCCASION-RUN"),
        ("x", True, "ASSIST-OCCASION-RUN"),
    ],
)
def test_a_rule_without_text_or_run_stores_nothing(text: str, run: object, code: str) -> None:
    assert runs.propose(text, run, lang="de") == Question(code)


@pytest.mark.req("FA-61")
def test_a_rule_waits_without_a_check_job_and_counts_against_the_limit() -> None:
    w = World()
    rid = w.watch()
    [r] = _run(w.store.listing(ANNA))
    assert r.id == rid and r.trigger == "anlass" and r.state == "geplant"
    # Nothing polls: only the notice of Flow moves the rule.
    assert w.tick(START + timedelta(days=30)) == []
    card = runs.propose("x", 1, lang="de")
    assert isinstance(card, runs.RunCard)
    with pytest.raises(ReminderError):
        _run(runs.create(w.store, ANNA, card, now=START, zone=BERLIN, max_active=1))


# --- ASS-15-A4: the run ends, Flow delivers the notice ------------------------------


@pytest.mark.req("FA-61", "FA-63")
def test_the_end_of_the_run_gives_exactly_one_reminder_with_the_reference_to_the_run() -> None:
    # Without a fallback channel: the one delivery in the preferred channel is all.
    w = World(_doc(fallback_channel="none"))
    rid = w.watch()
    assert w.notice(1, kind="completed", run=4711) == [rid]
    [r] = _run(w.store.listing(ANNA))
    assert r.state == "faellig" and r.refs == (RUN,)
    assert w.tick(AFTER) == ["delivered"]
    assert w.lines() == [
        "Erinnerung: Angebot nachfassen\nVerknüpfte Quelle: https://flow.example.org/runs/4711"
    ]
    # Flow sends the same delivery again, or another notice about the same run.
    assert w.notice(1, kind="completed", run=4711) == []
    assert w.notice(2, kind="completed", run=4711) == []
    assert w.tick(AFTER + timedelta(hours=1)) == []
    assert len(w.lines()) == 1
    [r] = _run(w.store.listing(ANNA))
    assert r.state == "zugestellt"


@pytest.mark.req("FA-63")
def test_the_reminder_goes_to_the_preferred_channel() -> None:
    w = World(_doc(preferred_channel="mail", fallback_channel="none"))
    w.watch()
    w.notice(1, kind="completed", run=4711)
    assert w.tick(AFTER) == ["delivered"]
    [mail] = w.outbox.sent
    assert mail["To"] == "anna@example.org"
    assert mail["Subject"] == "Erinnerung: Angebot nachfassen"
    assert w.lines() == []


@pytest.mark.req("FA-61", "SE-10")
@pytest.mark.parametrize(
    ("person", "fields"),
    [
        # Another run, a step of the same run, a notice without a run.
        (ANNA, {"kind": "completed", "run": 4712}),
        (ANNA, {"kind": "step", "run": 4711}),
        (ANNA, {"kind": "completed"}),
        # A notice for Ben about the run Anna waits for.
        (BEN, {"kind": "completed", "run": 4711}),
    ],
)
def test_only_the_end_of_the_named_run_for_her_makes_the_rule_due(
    person: str, fields: dict[str, Any]
) -> None:
    w = World()
    w.watch()
    assert w.notice(1, person, **fields) == []
    assert w.tick(AFTER) == []
    [r] = _run(w.store.listing(ANNA))
    assert r.state == "geplant"


@pytest.mark.req("FA-61")
def test_two_rules_on_the_same_run_each_give_one_reminder() -> None:
    w = World()
    first, second = w.watch(), w.watch()
    assert sorted(w.notice(1, kind="completed", run=4711)) == sorted([first, second])
    assert w.tick(AFTER) == ["delivered", "delivered"]
    assert len(w.lines()) == 2


@pytest.mark.req("FA-61")
def test_a_cancelled_rule_stays_quiet() -> None:
    w = World()
    rid = w.watch()
    [r] = _run(w.store.listing(ANNA))
    _run(rem.act(w.store, ANNA, rid, "cancel", version=r.version, now=START))
    assert w.notice(1, kind="completed", run=4711) == []
    assert w.tick(AFTER) == []


@pytest.mark.req("FA-61")
def test_after_a_restore_a_rule_on_a_run_is_not_held() -> None:
    # It needs no delegation: only a signed notice of Flow moves it (ASS-19-A4 holds
    # the rules that ask the archive with the person's delegation).
    w = World()
    w.watch()
    assert _run(w.store.hold_occasions(START)) == 0
    [r] = _run(w.store.listing(ANNA))
    assert r.state == "geplant"
