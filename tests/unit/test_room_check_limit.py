"""The limit of rights checks per room and minute (ASS-22-A11, ISB-B05 item 4).

A question in a group room needs one collective `check_access` per further
member. The gate takes these calls from a tally per room over a sliding
minute that every worker of the module shares; when a question would go over
the configured limit it takes nothing and the room gets public content only
(procedure 3) with a fixed notice. The setting is checked at the start.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import pytest
from papaia_kit.correlation import is_valid_correlation_id
from standins.room_checks import SharedTallies

from app.core.room_checks import (
    ENV,
    PER_MINUTE_MAX,
    WINDOW_S,
    Question,
    RoomCheckLimit,
    per_minute_from_env,
    room_key,
)

ROOM = "web:room:" + "a" * 32
OTHER = "web:room:" + "b" * 32


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def limit(n: int, store: SharedTallies | None = None) -> tuple[RoomCheckLimit, Clock]:
    clock = Clock()
    return RoomCheckLimit(store or SharedTallies(), n, clock=clock), clock


@pytest.mark.req("SE-11")
def test_ass_22_a11_question_n_plus_one_within_the_minute_falls_back() -> None:
    """ASS-22-A11: limit n per room and minute; question n+1 in the same minute takes nothing."""
    store = SharedTallies()
    lim, clock = limit(3, store)
    for _ in range(3):
        assert run(lim.take(ROOM, 1)) is True
        clock.now += 1
    assert run(lim.take(ROOM, 1)) is False
    # The refused question took nothing: the count is still n.
    assert run(store.used(ROOM, clock.now - WINDOW_S)) == 3


@pytest.mark.req("SE-11")
def test_ass_22_a11_a_question_is_taken_whole_or_not_at_all() -> None:
    """ASS-22-A11: a question that needs more calls than are left takes none of them."""
    store = SharedTallies()
    lim, clock = limit(30, store)
    assert run(lim.take(ROOM, 24)) is True
    assert run(lim.take(ROOM, 24)) is False
    assert run(lim.take(ROOM, 6)) is True
    assert run(store.used(ROOM, clock.now - WINDOW_S)) == 30
    # More than the limit at once is never possible, not even in an empty minute.
    assert run(limit(23)[0].take(ROOM, 24)) is False


@pytest.mark.req("SE-11")
def test_ass_22_a11_a_new_minute_allows_checks_again() -> None:
    """ASS-22-A11: the minute slides; what is older than 60 s no longer counts."""
    lim, clock = limit(2)
    assert run(lim.take(ROOM, 1))
    clock.now += 30
    assert run(lim.take(ROOM, 1))
    clock.now += 29
    assert not run(lim.take(ROOM, 1))
    clock.now += 2  # the first check is now 61 s old
    assert run(lim.take(ROOM, 1))
    assert not run(lim.take(ROOM, 1))
    # Exactly 60 s old still counts; a moment later it is gone.
    clock.now += WINDOW_S
    assert not run(lim.take(ROOM, 2))
    clock.now += 0.001
    assert run(lim.take(ROOM, 2))


@pytest.mark.req("SE-11")
def test_ass_22_a11_two_rooms_count_separately() -> None:
    """ASS-22-A11: a busy room does not use up the limit of another room."""
    lim, _ = limit(2)
    assert run(lim.take(ROOM, 2))
    assert not run(lim.take(ROOM, 1))
    assert run(lim.take(OTHER, 2))
    assert not run(lim.take(OTHER, 1))


@pytest.mark.req("SE-11")
def test_ass_22_a11_two_worker_processes_share_the_count() -> None:
    """ASS-22-A11: two workers of the gate on one store count together, also at once."""
    store = SharedTallies()
    one, clock = limit(10, store)
    two = RoomCheckLimit(store, 10, clock=clock)
    assert run(one.take(ROOM, 6))
    assert not run(two.take(ROOM, 6))
    assert run(two.take(ROOM, 4))
    assert not run(one.take(ROOM, 1))

    async def race() -> list[bool]:
        a, b = RoomCheckLimit(store, 10, clock=clock), RoomCheckLimit(store, 10, clock=clock)
        return list(await asyncio.gather(*(w.take(OTHER, 3) for w in (a, b) * 4)))

    taken = run(race())
    # Three questions of three calls fit into ten; the lock per room lets no fourth through.
    assert taken.count(True) == 3
    assert run(store.used(OTHER, clock.now - WINDOW_S)) == 9


@pytest.mark.req("SE-11")
def test_a_question_without_calls_takes_nothing_and_opens_no_tally() -> None:
    store = SharedTallies()
    lim, _ = limit(1, store)
    assert run(lim.take(ROOM, 0)) is True
    assert store.opened == 0 and store.rows == []
    with pytest.raises(ValueError, match="calls"):
        run(lim.take(ROOM, -1))


# -- the installation setting ------------------------------------------------------


@pytest.mark.req("SE-11")
@pytest.mark.parametrize("value", ["1", "240", str(PER_MINUTE_MAX), " 60 "])
def test_the_limit_is_read_from_the_installation_setting(value: str) -> None:
    assert per_minute_from_env({ENV: value}) == int(value)


@pytest.mark.req("SE-11")
@pytest.mark.parametrize(
    "env",
    [
        {},
        {ENV: ""},
        {ENV: "0"},
        {ENV: "-5"},
        {ENV: "zehn"},
        {ENV: "2.5"},
        {ENV: "1e3"},
        {ENV: str(PER_MINUTE_MAX + 1)},
    ],
)
def test_ass_22_a11_a_missing_or_wrong_limit_refuses_the_start(env: dict[str, str]) -> None:
    """ASS-22-A11: missing, zero, negative or non-integer: the gate does not start."""
    with pytest.raises(SystemExit) as stop:
        per_minute_from_env(env)
    text = str(stop.value)
    assert text.startswith(f"{ENV}: ")
    # German operator text naming the allowed range.
    assert "ganze Zahl" in text and f"1 bis {PER_MINUTE_MAX}" in text


# -- the question: correlation id and room ------------------------------------------


@pytest.mark.req("AR-16")
def test_a_question_keeps_a_valid_correlation_id_and_its_room() -> None:
    q = Question.new(ROOM)
    assert is_valid_correlation_id(q.correlation_id)
    assert Question.from_json(q.to_json()) == q


@pytest.mark.req("AR-16", "SE-11")
@pytest.mark.parametrize(
    "cid", ["", "a" * 65, "id with space", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.sig", 7, None]
)
def test_a_correlation_id_of_the_wrong_form_is_replaced(cid: object) -> None:
    """ASS-22-A13: a value from the caller is kept only in the form of the rule."""
    q = Question.from_json({"id": cid, "room": ROOM})
    assert is_valid_correlation_id(q.correlation_id) and q.correlation_id != cid
    assert q.room == ROOM


@pytest.mark.req("SE-11")
@pytest.mark.parametrize(
    "data",
    [
        None,
        "q",
        {"id": "c-1"},
        {"room": ROOM},
        {"id": "c-1", "room": ROOM, "person": "ben"},
        {"id": "c-1", "room": ""},
        {"id": "c-1", "room": "x" * 200},
        {"id": "c-1", "room": "web:!raum mit leerzeichen"},
        {"id": "c-1", "room": 5},
    ],
)
def test_a_question_of_the_wrong_shape_is_refused(data: object) -> None:
    with pytest.raises(ValueError, match="question"):
        Question.from_json(data)


@pytest.mark.req("SE-11")
def test_the_room_key_is_the_room_where_it_fits_and_a_digest_otherwise() -> None:
    assert room_key("web", "room:" + "a" * 32) == ROOM
    matrix = room_key("matrix", "!AbC:chat.example.test")
    assert matrix.startswith("matrix:sha256-") and "AbC" not in matrix
    assert matrix == room_key("matrix", "!AbC:chat.example.test")
    assert matrix != room_key("zulip", "!AbC:chat.example.test")
    for key in (ROOM, matrix, room_key("x" * 200, "y")):
        assert Question.from_json({"id": "c-1", "room": key}).room == key
