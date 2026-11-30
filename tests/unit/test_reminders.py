"""Reminders by time (F-ASS-12, F-ASS-14; ASS-13, ASS-14) without a running stack.

The store here is the one of a single process; `tests/live/test_reminders_live.py`
proves the same contract on assist-db, with two timers at once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.channels.web import MemoryWebChat
from app.core.reminders import (
    LIMIT_LINK,
    Card,
    Job,
    MemoryReminders,
    Question,
    ReminderError,
    create,
    deliver,
    from_intent,
    propose,
)

BERLIN = ZoneInfo("Europe/Berlin")
FRIDAY = datetime(2026, 11, 20, 14, 0, tzinfo=UTC)  # 15:00 in Berlin


async def _free(owner: str) -> bool:
    """No stop holds; the stops themselves: tests/api/test_reminders_api.py."""
    return False


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


# --- ASS-13: the card, a question instead of a guess ------------------------


@pytest.mark.req("FA-24")
def test_tomorrow_at_nine_on_friday_afternoon_gives_saturday_nine_with_a_card() -> None:
    card = propose("Blumen gießen", "morgen um neun", now=FRIDAY, zone=BERLIN)
    assert isinstance(card, Card)
    assert card.text == "Blumen gießen"
    assert card.due_at == datetime(2026, 11, 21, 8, 0, tzinfo=UTC)
    shown = card.as_dict("de")
    assert shown["when"] == "Samstag, 21.11.2026, 09:00 Uhr (Europe/Berlin, MEZ)"
    assert shown["actions"] == ["save", "change", "discard"]


@pytest.mark.req("FA-24")
def test_a_saved_reminder_has_a_card_with_change_and_cancel() -> None:
    store = MemoryReminders()
    card = _run(create(store, "anna", "Blumen gießen", "morgen um neun", now=FRIDAY, zone=BERLIN))
    assert isinstance(card, Card)
    assert card.id
    assert card.as_dict("de")["actions"] == ["change", "cancel"]
    assert [r.text for r in _run(store.active("anna"))] == ["Blumen gießen"]
    assert _run(store.active("ben")) == []


@pytest.mark.req("FA-24")
@pytest.mark.parametrize("expression", ["irgendwann", "", "am 31.2."])
def test_an_expression_that_cannot_be_resolved_asks_and_stores_nothing(expression: str) -> None:
    store = MemoryReminders()
    answer = _run(create(store, "anna", "Blumen", expression, now=FRIDAY, zone=BERLIN))
    assert isinstance(answer, Question)
    assert answer.code == "ASSIST-REMINDER-WHEN"
    assert _run(store.active("anna")) == []


@pytest.mark.req("FA-24")
@pytest.mark.parametrize("expression", ["heute um 9 Uhr", "am 1.11.2026", "2026-11-20 15:00"])
def test_a_moment_in_the_past_asks_and_stores_nothing(expression: str) -> None:
    # ASS-13-A4
    store = MemoryReminders()
    answer = _run(create(store, "anna", "Blumen", expression, now=FRIDAY, zone=BERLIN))
    assert isinstance(answer, Question)
    assert answer.code == "ASSIST-REMINDER-PAST"
    assert _run(store.active("anna")) == []


@pytest.mark.req("FA-24")
@pytest.mark.parametrize("text", ["", "   ", "x" * 501, "a\x00b"])
def test_a_text_that_is_empty_too_long_or_has_control_characters_is_refused(text: str) -> None:
    answer = propose(text, "morgen", now=FRIDAY, zone=BERLIN)
    assert isinstance(answer, Question)
    assert answer.code == "ASSIST-REMINDER-TEXT"


@pytest.mark.req("FA-24")
def test_at_the_limit_of_active_reminders_a_new_one_is_refused_with_a_link_to_the_list() -> None:
    # ASS-13-A5
    store = MemoryReminders()
    for i in range(3):
        _run(create(store, "anna", f"R{i}", "morgen", now=FRIDAY, zone=BERLIN, max_active=3))
    _run(create(store, "ben", "Bens", "morgen", now=FRIDAY, zone=BERLIN, max_active=3))
    with pytest.raises(ReminderError) as err:
        _run(create(store, "anna", "R3", "morgen", now=FRIDAY, zone=BERLIN, max_active=3))
    assert err.value.code == "ASSIST-REMINDER-LIMIT"
    assert LIMIT_LINK == "me:reminder"
    assert len(_run(store.active("anna"))) == 3  # noqa: PLR2004


@pytest.mark.req("FA-24")
def test_the_intent_of_the_model_gives_text_and_expression_and_its_own_moment_is_ignored() -> None:
    doc = {
        "absicht": "erinnern",
        "text": "Blumen gießen",
        "zeitausdruck": "morgen um neun",
        # A moment from the model is never taken (d&a 2.2).
        "zeitpunkt": "2030-01-01T00:00:00Z",
    }
    card = from_intent(doc, now=FRIDAY, zone=BERLIN)
    assert isinstance(card, Card)
    assert card.due_at == datetime(2026, 11, 21, 8, 0, tzinfo=UTC)


@pytest.mark.req("FA-24")
@pytest.mark.parametrize(
    "doc",
    [
        {"absicht": "keine"},
        {"absicht": "merken", "text": "Kaffee schwarz"},
        {"absicht": "erinnern", "text": 3, "zeitausdruck": "morgen"},
        {"absicht": "erinnern", "text": "x", "zeitausdruck": ["morgen"]},
        "erinnern",
    ],
)
def test_an_intent_without_a_reminder_wish_gives_no_card(doc: object) -> None:
    assert from_intent(doc, now=FRIDAY, zone=BERLIN) is None


# --- ASS-14: delivery exactly once, late after a restart ---------------------


def _reminder_due_in(store: MemoryReminders, minutes: int) -> datetime:
    card = _run(
        create(
            store,
            "anna",
            "Blumen gießen",
            f"in {minutes} Minuten",
            now=FRIDAY,
            zone=BERLIN,
        )
    )
    assert isinstance(card, Card)
    return card.due_at


def _texts(chat: MemoryWebChat, person: str) -> list[str]:
    return [ln.text for ln in _run(chat.lines(person))]


@pytest.mark.req("FA-61")
def test_a_due_reminder_is_shown_in_the_chat_window_of_its_owner_only() -> None:
    store, chat = MemoryReminders(), MemoryWebChat()
    due = _reminder_due_in(store, 2)

    async def send(job: Job) -> bool:
        return (
            await deliver(store, chat, job, stopped=_free, now=due + timedelta(seconds=15))
            != "early"
        )

    assert _run(store.fire_due(due - timedelta(seconds=1), send)) == 0
    assert _run(store.fire_due(due + timedelta(seconds=15), send)) == 1
    assert _texts(chat, "anna") == ["Erinnerung: Blumen gießen"]
    assert _texts(chat, "ben") == []
    assert [r.state for r in _run(store.active("anna"))] == ["zugestellt"]


@pytest.mark.req("FA-24")
def test_a_delivered_reminder_no_longer_counts_toward_the_limit_of_open_reminders() -> None:
    # Delivered reminders cannot be confirmed or cancelled yet (ASSIST-018);
    # they must not pile up until the limit refuses every new reminder.
    store, chat = MemoryReminders(), MemoryWebChat()
    due = _reminder_due_in(store, 2)
    _run(create(store, "anna", "Zweite", "morgen", now=FRIDAY, zone=BERLIN, max_active=2))

    async def send(job: Job) -> bool:
        return await deliver(store, chat, job, stopped=_free, now=due) != "early"

    assert _run(store.fire_due(due, send)) == 1
    card = _run(create(store, "anna", "Dritte", "morgen", now=FRIDAY, zone=BERLIN, max_active=2))
    assert isinstance(card, Card)
    with pytest.raises(ReminderError) as err:
        _run(create(store, "anna", "Vierte", "morgen", now=FRIDAY, zone=BERLIN, max_active=2))
    assert err.value.code == "ASSIST-REMINDER-LIMIT"


@pytest.mark.req("FA-61")
def test_restart_during_the_due_window_delivers_once() -> None:
    """The timer sends, the window shows the line, then everything stops before
    the timer marks its job. After the restart the job is sent again: no second line."""
    store, chat = MemoryReminders(), MemoryWebChat()
    due = _reminder_due_in(store, 2)
    first = due + timedelta(seconds=10)

    class CrashError(Exception):
        pass

    async def send_then_crash(job: Job) -> bool:
        await deliver(store, chat, job, stopped=_free, now=first)
        raise CrashError

    with pytest.raises(CrashError):
        _run(store.fire_due(first, send_then_crash))
    # The crash took the timer's transaction with it: the job is not marked.
    again = due + timedelta(minutes=5)

    async def send(job: Job) -> bool:
        return await deliver(store, chat, job, stopped=_free, now=again) != "early"

    assert _run(store.fire_due(again, send)) == 1
    assert _run(store.fire_due(again + timedelta(minutes=1), send)) == 0
    assert _texts(chat, "anna") == ["Erinnerung: Blumen gießen"]


@pytest.mark.req("FA-61")
def test_after_five_minutes_down_the_reminder_comes_once_and_marked_late() -> None:
    # ASS-14-A2: all services stopped before the due time, started 5 minutes after.
    store, chat = MemoryReminders(), MemoryWebChat()
    due = _reminder_due_in(store, 2)
    back = due + timedelta(minutes=5)

    async def send(job: Job) -> bool:
        return await deliver(store, chat, job, stopped=_free, now=back) != "early"

    assert _run(store.fire_due(back, send)) == 1
    assert _run(store.fire_due(back + timedelta(seconds=15), send)) == 0
    assert _texts(chat, "anna") == [
        "Erinnerung: Blumen gießen\nVerspätet zugestellt; fällig war 20.11.2026, 15:02 Uhr."
    ]


@pytest.mark.req("FA-61")
def test_up_to_two_minutes_after_the_due_time_it_is_not_late() -> None:
    store, chat = MemoryReminders(), MemoryWebChat()
    due = _reminder_due_in(store, 2)
    at = due + timedelta(seconds=120)

    async def send(job: Job) -> bool:
        return await deliver(store, chat, job, stopped=_free, now=at) != "early"

    _run(store.fire_due(at, send))
    assert _texts(chat, "anna") == ["Erinnerung: Blumen gießen"]


@pytest.mark.req("FA-61")
def test_a_failed_send_leaves_the_job_for_the_next_round() -> None:
    store, chat = MemoryReminders(), MemoryWebChat()
    due = _reminder_due_in(store, 2)

    async def refused(job: Job) -> bool:
        return False

    async def send(job: Job) -> bool:
        return (
            await deliver(store, chat, job, stopped=_free, now=due + timedelta(seconds=30))
            != "early"
        )

    assert _run(store.fire_due(due, refused)) == 0
    assert _run(store.fire_due(due + timedelta(seconds=15), send)) == 1
    assert len(_texts(chat, "anna")) == 1


@pytest.mark.req("FA-61")
def test_two_timers_at_once_deliver_each_of_twenty_reminders_once() -> None:
    # ASS-14-A3
    store, chat = MemoryReminders(), MemoryWebChat()
    for i in range(20):
        _run(create(store, f"p{i % 4}", f"R{i}", "in 2 Minuten", now=FRIDAY, zone=BERLIN))
    at = FRIDAY + timedelta(minutes=3)
    sent: list[str] = []

    async def send(job: Job) -> bool:
        sent.append(job.job_id)
        await asyncio.sleep(0)
        return await deliver(store, chat, job, stopped=_free, now=at) != "early"

    async def both() -> list[int]:
        return list(await asyncio.gather(store.fire_due(at, send), store.fire_due(at, send)))

    counts = _run(both())
    assert sum(counts) == 20  # noqa: PLR2004
    assert len(sent) == len(set(sent)) == 20  # noqa: PLR2004
    assert sum(len(_texts(chat, f"p{i}")) for i in range(4)) == 20  # noqa: PLR2004


@pytest.mark.req("FA-61")
def test_the_job_the_timer_sees_holds_no_text_no_owner_and_no_reminder_id() -> None:
    store = MemoryReminders()
    _reminder_due_in(store, 2)
    seen: list[Job] = []

    async def send(job: Job) -> bool:
        seen.append(job)
        return True

    _run(store.fire_due(FRIDAY + timedelta(minutes=3), send))
    assert len(seen) == 1
    assert set(vars(seen[0])) == {"job_id", "kind", "due_at"}
    assert "Blumen" not in repr(seen[0]) and "anna" not in repr(seen[0])


@pytest.mark.req("FA-61")
def test_a_job_id_the_store_does_not_know_delivers_nothing_and_is_settled() -> None:
    # Settled: the timer marks it and does not send it again.
    store, chat = MemoryReminders(), MemoryWebChat()
    job = Job("0" * 32, "due", FRIDAY)
    assert _run(deliver(store, chat, job, stopped=_free, now=FRIDAY)) == "settled"
    assert _texts(chat, "anna") == []


@pytest.mark.req("FA-61")
def test_a_job_whose_time_has_not_come_delivers_nothing_and_stays() -> None:
    store, chat = MemoryReminders(), MemoryWebChat()
    due = _reminder_due_in(store, 30)
    jobs: list[Job] = []

    async def keep(job: Job) -> bool:
        jobs.append(job)
        return False

    _run(store.fire_due(due, keep))
    assert (
        _run(deliver(store, chat, jobs[0], stopped=_free, now=due - timedelta(minutes=10)))
        == "early"
    )
    assert _texts(chat, "anna") == []


@pytest.mark.req("FA-61")
def test_a_webhook_id_is_taken_once_and_kept_for_a_day() -> None:
    store = MemoryReminders()
    assert _run(store.seen("w1", FRIDAY)) is False
    assert _run(store.seen("w1", FRIDAY + timedelta(hours=23))) is True
    assert _run(store.seen("w1", FRIDAY + timedelta(hours=23, minutes=30))) is True
    assert _run(store.seen("w1", FRIDAY + timedelta(hours=25))) is False


@pytest.mark.req("FA-73")
def test_a_stop_of_the_owner_delivers_nothing_and_leaves_the_job() -> None:
    store, chat = MemoryReminders(), MemoryWebChat()
    due = _reminder_due_in(store, 2)
    asked: list[str] = []

    async def held(owner: str) -> bool:
        asked.append(owner)
        return True

    async def send(job: Job) -> bool:
        return await deliver(store, chat, job, stopped=held, now=due) == "delivered"

    assert _run(store.fire_due(due, send)) == 0
    assert asked == ["anna"]
    assert _texts(chat, "anna") == []
    assert [r.state for r in _run(store.active("anna"))] == ["geplant"]
