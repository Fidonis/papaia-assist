"""List, change, postpone and cancel reminders (F-ASS-15 Nr. 7, F-ASS-16, d&a 2.7; ASS-18, ASS-20).

The store here is the one of a single process; `tests/live/test_reminders_live.py`
proves the same transitions on assist-db. Time is the test clock of each test:
the timer round and the delivery run at the moment the test names.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.channels.web import MemoryWebChat
from app.core import reminders as rem
from app.core.reminders import (
    Card,
    Job,
    Listing,
    MemoryReminders,
    MoveCard,
    Question,
    Reminder,
    ReminderError,
)

BERLIN = ZoneInfo("Europe/Berlin")
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)  # 15:00 in Berlin


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


async def _free(owner: str) -> bool:
    return False


class World:
    """One person's reminders, the window and the due service at a test clock."""

    def __init__(self, *, recurring: bool = True) -> None:
        self.store = MemoryReminders()
        self.chat = MemoryWebChat()
        self.recurring = recurring

    def create(self, text: str, when: str, owner: str = "anna", *, at: datetime = FRIDAY) -> str:
        card = _run(
            rem.create(self.store, owner, text, when, now=at, zone=BERLIN, recurring=self.recurring)
        )
        assert isinstance(card, Card), card
        return card.id

    def get(self, rid: str, owner: str = "anna") -> Reminder:
        found = _run(self.store.get(owner, rid))
        assert found is not None
        return found

    def act(self, rid: str, action: str, *, at: datetime, owner: str = "anna", **kw: Any) -> Any:
        version = kw.pop("version", None)
        if version is None:
            version = self.get(rid, owner).version
        return _run(
            rem.act(
                self.store,
                owner,
                rid,
                action,
                version=version,
                now=at,
                recurring=self.recurring,
                **kw,
            )
        )

    def tick(self, at: datetime) -> int:
        """One round of the due service at `at`: every due job goes to assist-api."""

        async def send(job: Job) -> bool:
            outcome = await rem.deliver(self.store, self.chat, job, now=at, stopped=_free)
            return outcome != "early"

        return _run(self.store.fire_due(at, send))

    def lines(self, owner: str = "anna") -> list[str]:
        return [ln.text for ln in _run(self.chat.lines(owner))]


# --- ASS-18-A1: the list -------------------------------------------------------


@pytest.mark.req("FA-61")
def test_three_planned_and_one_delivered_are_listed_with_text_trigger_state_and_due() -> None:
    w = World()
    w.create("Rechnung zahlen", "heute um 15:30")
    w.create("Blumen gießen", "morgen um neun")
    w.create("Müll rausbringen", "Montag um 7")
    w.create("Anruf Bank", "übermorgen um 10")
    w.tick(datetime(2026, 11, 20, 14, 31, tzinfo=UTC))
    listed = _run(w.store.listing("anna"))
    assert len(listed) == 4  # noqa: PLR2004
    by_text = {r.text: rem.view(r, "de") for r in listed}
    delivered = by_text["Rechnung zahlen"]
    assert delivered["state"] == "zugestellt"
    assert delivered["trigger"] == "zeit"
    assert delivered["delivered"] == {
        "at": "2026-11-20T14:31:00Z",
        "channel": "chat",
        "late": False,
        "caught_up": False,
    }
    assert delivered["actions"] == ["done", "snooze"]
    planned = by_text["Blumen gießen"]
    assert planned["state"] == "geplant"
    assert planned["due_at"] == "2026-11-21T08:00:00Z"
    assert planned["when"].startswith("Samstag, 21.11.2026, 09:00 Uhr")
    assert planned["delivered"] is None
    assert planned["actions"] == ["change", "cancel"]
    assert _run(w.store.listing("ben")) == []


# --- ASS-18-A2: change the time --------------------------------------------------


@pytest.mark.req("FA-61")
def test_a_changed_time_delivers_at_the_new_time_and_not_at_the_old_one() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    changed = w.act(rid, "change", at=FRIDAY, when="morgen um 11")
    assert changed.due_at == datetime(2026, 11, 21, 10, 0, tzinfo=UTC)
    assert changed.version == 2  # noqa: PLR2004
    assert changed.state == "geplant"
    w.tick(datetime(2026, 11, 21, 8, 1, tzinfo=UTC))
    assert w.lines() == []
    w.tick(datetime(2026, 11, 21, 10, 0, 30, tzinfo=UTC))
    assert w.lines() == ["Erinnerung: Blumen gießen"]
    w.tick(datetime(2026, 11, 21, 12, 0, tzinfo=UTC))
    assert len(w.lines()) == 1


@pytest.mark.req("FA-61")
def test_a_change_from_an_older_page_is_refused_and_changes_nothing() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    w.act(rid, "change", at=FRIDAY, when="morgen um 11")
    with pytest.raises(ReminderError) as err:
        w.act(rid, "change", at=FRIDAY, when="morgen um 12", version=1)
    assert err.value.code == "ASSIST-REMINDER-STALE"
    assert w.get(rid).due_at == datetime(2026, 11, 21, 10, 0, tzinfo=UTC)


@pytest.mark.req("FA-61")
@pytest.mark.parametrize(
    ("when", "code"), [("heute um 9 Uhr", "ASSIST-REMINDER-PAST"), ("bald", "ASSIST-REMINDER-WHEN")]
)
def test_a_change_to_a_past_or_unclear_time_is_refused(when: str, code: str) -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    with pytest.raises(ReminderError) as err:
        w.act(rid, "change", at=FRIDAY, when=when)
    assert err.value.code == code
    assert w.get(rid).version == 1


@pytest.mark.req("FA-61")
def test_another_persons_reminder_is_unknown_and_stays_as_it_is() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    with pytest.raises(ReminderError) as err:
        w.act(rid, "cancel", at=FRIDAY, owner="ben", version=1)
    assert err.value.code == "ASSIST-REMINDER-UNKNOWN"
    assert w.get(rid).state == "geplant"


# --- ASS-18-A3: cancel -------------------------------------------------------------


@pytest.mark.req("FA-61")
def test_a_cancelled_reminder_is_not_delivered_and_deleted_after_the_retention() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    cancelled = w.act(rid, "cancel", at=FRIDAY)
    assert cancelled.state == "abgesagt"
    w.tick(datetime(2026, 11, 21, 8, 1, tzinfo=UTC))
    assert w.lines() == []
    assert w.get(rid).state == "abgesagt"
    view = rem.view(w.get(rid), "de")
    assert view["actions"] == ["restore"]
    # Still there the day before the retention ends, gone after it.
    w.tick(FRIDAY + timedelta(days=rem.KEEP_DAYS - 1))
    assert _run(w.store.get("anna", rid)) is not None
    w.tick(FRIDAY + timedelta(days=rem.KEEP_DAYS, seconds=1))
    assert _run(w.store.get("anna", rid)) is None
    assert w.lines() == []


@pytest.mark.req("FA-61")
def test_a_restored_reminder_is_planned_again_and_a_past_one_comes_at_once() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    w.act(rid, "cancel", at=FRIDAY)
    later = datetime(2026, 11, 22, 9, 0, tzinfo=UTC)
    restored = w.act(rid, "restore", at=later)
    assert restored.state == "geplant"
    assert restored.due_at == later
    w.tick(later + timedelta(seconds=15))
    assert w.lines() == ["Erinnerung: Blumen gießen"]
    # The retention job of the cancellation is gone with it.
    w.tick(FRIDAY + timedelta(days=rem.KEEP_DAYS + 1))
    assert _run(w.store.get("anna", rid)) is not None


@pytest.mark.req("FA-61")
def test_an_action_that_does_not_fit_the_state_is_refused() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    for action in ("snooze", "done", "restore"):
        with pytest.raises(ReminderError) as err:
            w.act(rid, action, at=FRIDAY)
        assert err.value.code == "ASSIST-REMINDER-NOT-NOW"
    with pytest.raises(ReminderError) as err:
        w.act(rid, "fly", at=FRIDAY)
    assert err.value.code == "ASSIST-REMINDER-ACTION"


# --- ASS-18-A4: "in einer Stunde erneut" -------------------------------------------


@pytest.mark.req("FA-61")
def test_again_in_an_hour_delivers_exactly_once_more_an_hour_later() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    due = datetime(2026, 11, 21, 8, 0, tzinfo=UTC)
    w.tick(due)
    assert w.get(rid).state == "zugestellt"
    snoozed = w.act(rid, "snooze", at=due + timedelta(minutes=2))
    assert snoozed.state == "verschoben"
    assert snoozed.due_at == due + timedelta(hours=1, minutes=2)
    w.tick(due + timedelta(minutes=30))
    assert len(w.lines()) == 1
    w.tick(due + timedelta(hours=1, minutes=2))
    w.tick(due + timedelta(hours=1, minutes=3))
    w.tick(due + timedelta(hours=5))
    assert w.lines() == ["Erinnerung: Blumen gießen"] * 2
    assert w.get(rid).state == "zugestellt"


@pytest.mark.req("FA-61")
def test_done_ends_a_delivered_reminder() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    w.tick(datetime(2026, 11, 21, 8, 0, tzinfo=UTC))
    done = w.act(rid, "done", at=datetime(2026, 11, 21, 8, 5, tzinfo=UTC))
    assert done.state == "bestaetigt"
    assert rem.view(done, "de")["actions"] == []


# --- ASS-20-A1: recurring ----------------------------------------------------------


@pytest.mark.req("FA-61")
def test_every_monday_at_eight_is_delivered_on_three_mondays_and_not_after_cancelling() -> None:
    w = World()
    rid = w.create("Wochenplan", "jeden Montag um 8")
    r = w.get(rid)
    assert r.recurrence == "weekly:mo"
    assert r.due_at == datetime(2026, 11, 23, 7, 0, tzinfo=UTC)
    mondays = [datetime(2026, 11, 23, 7, 0, 5, tzinfo=UTC) + timedelta(weeks=i) for i in range(3)]
    for monday in mondays:
        w.tick(monday)
        w.tick(monday + timedelta(days=1))
    assert w.lines() == ["Erinnerung: Wochenplan"] * 3
    assert w.get(rid).state == "geplant"
    assert w.get(rid).due_at == datetime(2026, 12, 14, 7, 0, tzinfo=UTC)
    w.act(rid, "cancel", at=mondays[-1] + timedelta(days=2))
    w.tick(datetime(2026, 12, 14, 7, 1, tzinfo=UTC))
    w.tick(datetime(2026, 12, 21, 7, 1, tzinfo=UTC))
    assert len(w.lines()) == 3  # noqa: PLR2004


@pytest.mark.req("FA-61")
def test_without_the_setting_a_recurring_reminder_is_refused() -> None:
    w = World(recurring=False)
    answer = _run(
        rem.create(
            w.store,
            "anna",
            "Wochenplan",
            "jeden Montag um 8",
            now=FRIDAY,
            zone=BERLIN,
            recurring=False,
        )
    )
    assert isinstance(answer, Question)
    assert answer.code == "ASSIST-REMINDER-REPEAT"
    assert _run(w.store.listing("anna")) == []


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    ("expression", "rest", "rule"),
    [
        ("jeden Montag um 8", "montag um 8", "weekly:mo"),
        ("jeden Tag um 7 Uhr", "um 7 uhr", "daily"),
        ("täglich um 7", "um 7", "daily"),
        ("werktags um 9", "um 9", "weekdays"),
        ("jeden Monat am 1. um 9", "am 1. um 9", "monthly"),
        ("morgen um 9", "morgen um 9", "none"),
    ],
)
def test_the_repetition_is_read_from_the_sentence(expression: str, rest: str, rule: str) -> None:
    assert rem.split_recurrence(expression) == (rest, rule)


@pytest.mark.req("FA-24")
def test_the_next_moment_follows_the_wall_clock_and_skips_short_months() -> None:
    monday = datetime(2026, 10, 19, 6, 0, tzinfo=UTC)  # 08:00 summer time
    nxt = rem.next_due(monday, "weekly:mo", BERLIN, after=monday)
    assert nxt == datetime(2026, 10, 26, 7, 0, tzinfo=UTC)  # 08:00 winter time
    friday = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
    assert rem.next_due(friday, "weekdays", BERLIN, after=friday) == datetime(
        2026, 11, 23, 8, 0, tzinfo=UTC
    )
    jan31 = datetime(2027, 1, 31, 8, 0, tzinfo=UTC)
    assert rem.next_due(jan31, "monthly:31", BERLIN, after=jan31) == datetime(
        2027, 3, 31, 7, 0, tzinfo=UTC
    )
    assert rem.next_due(jan31, "none", BERLIN, after=jan31) is None
    assert rem.valid_rule("weekly:mo,we")
    for bad in ("weekly:", "weekly:xx", "monthly:32", "hourly", "weekly:mo,mo"):
        assert not rem.valid_rule(bad)


# --- ASS-18-A5: in the conversation ----------------------------------------------


@pytest.mark.req("FA-61")
def test_show_reminders_lists_them_in_the_conversation() -> None:
    w = World()
    w.create("Blumen gießen", "morgen um neun")
    w.create("Müll rausbringen", "Montag um 7")
    answer = _run(
        rem.answer(
            w.store, "anna", {"absicht": "erinnerungen_zeigen"}, now=FRIDAY, zone=BERLIN, lang="de"
        )
    )
    assert isinstance(answer, Listing)
    text = answer.text("de")
    assert "Blumen gießen: Kommt am Samstag, 21.11.2026, 09:00 Uhr" in text
    assert "Müll rausbringen: Kommt am Montag, 23.11.2026, 07:00 Uhr" in text
    assert text.index("Blumen") < text.index("Müll")


@pytest.mark.req("FA-61")
def test_move_a_reminder_gives_a_confirmation_card_and_changes_nothing_yet() -> None:
    w = World()
    rid = w.create("Blumen gießen", "morgen um neun")
    doc = {"absicht": "erinnerung_verschieben", "ziel": "blumen", "zeitausdruck": "morgen um 11"}
    card = _run(rem.answer(w.store, "anna", doc, now=FRIDAY, zone=BERLIN, lang="de"))
    assert isinstance(card, MoveCard)
    shown = card.as_dict("de")
    assert shown["id"] == rid
    assert shown["due_at"] == "2026-11-21T10:00:00Z"
    assert shown["actions"] == ["confirm", "discard"]
    assert shown["confirm"] == {
        "action": "postpone",
        "version": 1,
        "due_at": "2026-11-21T10:00:00Z",
    }
    assert w.get(rid).due_at == datetime(2026, 11, 21, 8, 0, tzinfo=UTC)
    moved = w.act(rid, "postpone", at=FRIDAY, due_at=datetime(2026, 11, 21, 10, 0, tzinfo=UTC))
    assert moved.state == "verschoben"
    w.tick(datetime(2026, 11, 21, 8, 1, tzinfo=UTC))
    assert w.lines() == []
    w.tick(datetime(2026, 11, 21, 10, 0, tzinfo=UTC))
    assert w.lines() == ["Erinnerung: Blumen gießen"]


@pytest.mark.req("FA-61")
@pytest.mark.parametrize("ziel", ["", "Steuer", "e"])
def test_move_without_exactly_one_matching_reminder_asks_back(ziel: str) -> None:
    w = World()
    w.create("Blumen gießen", "morgen um neun")
    w.create("Müll rausbringen", "Montag um 7")
    doc = {"absicht": "erinnerung_verschieben", "ziel": ziel, "zeitausdruck": "morgen um 11"}
    answer = _run(rem.answer(w.store, "anna", doc, now=FRIDAY, zone=BERLIN, lang="de"))
    assert isinstance(answer, Question)
    assert answer.code == "ASSIST-REMINDER-WHICH"


@pytest.mark.req("FA-61")
def test_another_wish_or_another_persons_reminders_give_nothing() -> None:
    w = World()
    w.create("Blumen gießen", "morgen um neun", owner="ben")
    assert (
        _run(rem.answer(w.store, "anna", {"absicht": "wetter"}, now=FRIDAY, zone=BERLIN, lang="de"))
        is None
    )
    listing = _run(
        rem.answer(
            w.store, "anna", {"absicht": "erinnerungen_zeigen"}, now=FRIDAY, zone=BERLIN, lang="de"
        )
    )
    assert isinstance(listing, Listing)
    assert "Blumen" not in listing.text("de")
    doc = {"absicht": "erinnerung_verschieben", "ziel": "Blumen", "zeitausdruck": "morgen um 11"}
    moved = _run(rem.answer(w.store, "anna", doc, now=FRIDAY, zone=BERLIN, lang="de"))
    assert isinstance(moved, Question)
