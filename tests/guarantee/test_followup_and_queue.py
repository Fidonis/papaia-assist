"""Follow-ups (FA-15) and the work queue with ranking (OP-04)."""

from __future__ import annotations

import random

import pytest

from app.core.followup import FollowUps
from app.core.workqueue import RANK, Job, WorkQueue

DAY = 86400.0


@pytest.mark.req("FA-15")
def test_hint_with_draft_after_the_deadline_unless_answered() -> None:
    f = FollowUps()
    f.track("anna", sent="m1", thread="t1", due=3 * DAY, sent_at=0.0)
    f.track("anna", sent="m2", thread="t2", due=3 * DAY, sent_at=0.0)
    assert f.due("anna", now=2 * DAY) == []
    f.answered(thread="t2")
    hints = f.due("anna", now=3 * DAY + 1)
    assert [(h.sent, h.draft) for h in hints] == [("m1", True)]
    assert f.due("anna", now=4 * DAY) == []  # one hint only


@pytest.mark.req("FA-15")
def test_follow_ups_belong_to_the_person() -> None:
    f = FollowUps()
    f.track("anna", sent="m1", thread="t1", due=DAY, sent_at=0.0)
    assert f.due("ben", now=2 * DAY) == []


@pytest.mark.req("OP-04")
def test_rank_is_conversation_then_classification_then_overview() -> None:
    q = WorkQueue()
    for kind in ("overview", "classify", "chat", "classify", "overview", "chat"):
        q.push(Job(kind, f"{kind}"), at=0.0)
    order = [q.pop(lane="shared").kind for _ in range(6)]  # type: ignore[union-attr]
    assert order == ["chat", "chat", "classify", "classify", "overview", "overview"]
    assert RANK == ("chat", "classify", "overview")


@pytest.mark.req("OP-04")
@pytest.mark.sector("H-11")
def test_backlog_is_visible() -> None:
    q = WorkQueue()
    q.push(Job("classify", "m1"), at=0.0)
    q.push(Job("classify", "m2"), at=5.0)
    assert q.backlog(now=65.0) == {"classify": {"count": 2, "oldest_s": 65.0}}


def _simulate(seed: int, persons: int, factor: float) -> tuple[int, int, list[float], int]:
    """Discrete simulation of one working day at `factor` times the planned load.

    Service times are stand-ins: classification 17.5 s (MP-S7, 7B on CPU),
    conversation 6 s, overview 30 s. Two model slots, one reserved for
    conversation. Returns jobs in, jobs out, conversation latencies and the
    peak backlog.
    """
    rng = random.Random(seed)
    service = {"chat": 6.0, "classify": 17.5, "overview": 30.0}
    day = 8 * 3600.0
    mails = int(40 * persons * factor)
    chats = int(10 * persons)
    arrivals = sorted(
        [(rng.uniform(0, day), "classify") for _ in range(mails)]
        + [(rng.uniform(0, day), "chat") for _ in range(chats)]
        + [(rng.uniform(0, 600), "overview") for _ in range(persons)]
    )
    q = WorkQueue()
    lanes = {"chat": 0.0, "shared": 0.0}  # time each slot is free again
    latencies: list[float] = []
    done = peak = i = 0
    now = 0.0
    while i < len(arrivals) or len(q):
        next_arrival = arrivals[i][0] if i < len(arrivals) else float("inf")
        best: tuple[float, str] | None = None
        for lane, free_at in lanes.items():
            if q.can_pop(lane=lane):
                t = max(free_at, now)
                if best is None or t < best[0]:
                    best = (t, lane)
        if best is not None and best[0] <= next_arrival:
            now, lane = best
            job = q.pop(lane=lane)
            assert job is not None
            lanes[lane] = now + service[job.kind]
            if job.kind == "chat":
                latencies.append(lanes[lane] - job.at)
            done += 1
        else:
            now = next_arrival
            q.push(Job(arrivals[i][1], str(i)), at=now)
            i += 1
            peak = max(peak, len(q))
    return len(arrivals), done, latencies, peak


@pytest.mark.req("OP-04")
@pytest.mark.sector("H-11")
def test_five_times_the_daily_load_loses_nothing_and_keeps_conversations_fast() -> None:
    n_in, n_out, lat, peak = _simulate(seed=1, persons=5, factor=5.0)
    assert n_out == n_in
    assert peak > 0
    lat.sort()
    assert lat[int(0.95 * len(lat))] <= 10.0  # NF-02 without tools
