"""Meeting assistant (FA-32, scenario L9 without model)."""

from __future__ import annotations

import pytest

from app.core.content import DataClass
from app.core.meeting import Meeting, MeetingError
from app.flows.catalog import load
from app.models.policy import ModelPolicy, ModelRoute, PolicyError

POLICY = ModelPolicy(
    [
        ModelRoute("local-medium", local=True, fit=True),
        ModelRoute("hosted-large", local=False, fit=True, max_class=DataClass.INTERNAL),
    ]
)


def meeting() -> Meeting:
    return Meeting(
        room="!gf:x",
        data_class=DataClass.CONFIDENTIAL,
        members=frozenset({"@anna:x", "@ben:x", "@dora:x"}),
        chair="@dora:x",
    )


@pytest.mark.req("FA-32")
def test_items_are_collected_by_call_and_listed_as_draft() -> None:
    m = meeting()
    assert m.collect("Auf die Tagesordnung: Budget 2027", sender="@anna:x")
    assert m.collect("TOP: Neue Räume", sender="@ben:x")
    assert m.collect("top - budget 2027", sender="@ben:x") is None  # already listed
    assert m.collect("Wie spät ist es?", sender="@ben:x") is None
    assert m.collect("TOP: Fremdes Thema", sender="@guest:x") is None  # not a member
    draft = m.agenda_draft("de")
    assert draft.startswith("Entwurf")
    assert "1. Budget 2027 (@anna:x)" in draft and "2. Neue Räume (@ben:x)" in draft


@pytest.mark.req("FA-32")
def test_confidential_room_uses_only_local_models() -> None:
    m = meeting()
    assert m.draft_route(POLICY, prefer="local-medium").local
    with pytest.raises(PolicyError):
        m.draft_route(POLICY, prefer="hosted-large")


@pytest.mark.req("FA-32", "SE-23")
def test_minutes_go_to_the_wiki_only_through_the_reviewed_workflow() -> None:
    m = meeting()
    run = m.minutes_run(
        principal="@dora:x", target="wiki:gf/protokolle/2026-11-17", text="Beschlüsse: ..."
    )
    assert run["workflow"] == "meeting-minutes"
    wf = load("meeting-minutes")
    required = wf["spec"]["triggers"][0]["input_schema"]["required"]
    assert set(required) <= set(run["input"])


@pytest.mark.req("FA-32")
def test_tasks_are_handed_out_only_after_the_minutes_were_approved() -> None:
    m = meeting()
    tasks = [("@anna:x", "Budget vorbereiten"), ("@guest:x", "x")]
    with pytest.raises(MeetingError):
        m.task_runs(tasks, minutes_approved=False)
    runs = m.task_runs(tasks, minutes_approved=True)
    assert [r["input"]["person"] for r in runs] == ["@anna:x"]
    assert all(r["workflow"] == "task-handout" for r in runs)
