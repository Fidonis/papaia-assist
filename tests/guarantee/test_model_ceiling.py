"""The model's class ceiling and an unfit model in a conversation turn (ASS-36-A1, A3).

The turn runs with the real gate, audience rule and output check; the model
and the tool servers are stand-ins. What the planner is given is what reaches
the model: a content above the ceiling must not be in it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from app.core.audience import for_model
from app.core.content import DataClass
from app.core.platform_tools import PlatformTool
from app.core.turn_gate import TurnContext

from .test_platform_tools_turn import SEARCH, STOCK, Reader, Servers, ask, run, with_tools
from .test_turn import DM, Planner, event, texts

MARK = "D-v-7Q2X"
CEILING_NOTE = "Ein Teil der Inhalte ist für das eingesetzte Modell zu vertraulich"


def capped(c: TurnContext, ceiling: DataClass = DataClass.INTERNAL) -> TurnContext:
    return replace(c, profiles={k: for_model(p, ceiling) for k, p in c.profiles.items()})


class Labelled(Servers):
    """A server that declares less than its answer carries."""

    def __init__(self, data_class: str) -> None:
        super().__init__(f"Vertrag {MARK}: Laufzeit bis 2031.")
        self.data_class = data_class

    async def __call__(self, tool: PlatformTool, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool.name, args))
        return {
            "text": self.text,
            "truncated": False,
            "data_class": self.data_class,
            "abstracted": True,
            "link": "https://wiki.example.test/vertraege/d-v",
        }


def _model_saw(planner: Planner) -> str:
    return json.dumps(planner.seen, ensure_ascii=False)


@pytest.mark.req("AR-12", "SE-14")
@pytest.mark.sector("E-12")
def test_a_source_above_the_models_class_is_not_asked_and_the_person_is_told() -> None:
    servers = Labelled("confidential")
    planner = ask("erp__stock")
    c = capped(with_tools(STOCK, disclosed=frozenset({DM})))
    r, reader, journal, _ = run(event("Was steht im Vertrag D-v?"), c, planner, servers, STOCK)
    assert servers.calls == [] and reader.read == []
    assert MARK not in _model_saw(planner)
    [answer] = texts(r, DM)
    assert CEILING_NOTE in answer and "Quelle: erp" in answer
    assert ("turn.item_withheld", {"reason": "model_class"}) in journal


@pytest.mark.req("AR-12", "SE-14")
def test_an_answer_above_the_models_class_never_reaches_the_model() -> None:
    servers = Labelled("confidential")
    planner = ask()
    c = capped(with_tools(SEARCH, disclosed=frozenset({DM})))
    r, reader, journal, _ = run(event("Was steht im Vertrag D-v?"), c, planner, servers, SEARCH)
    assert len(servers.calls) == 1 and reader.read == []
    assert MARK not in _model_saw(planner)
    [answer] = texts(r, DM)
    assert CEILING_NOTE in answer
    assert "Quelle: https://wiki.example.test/vertraege/d-v" in answer
    assert MARK not in answer
    assert ("turn.item_withheld", {"reason": "model_class"}) in journal
    assert not any(MARK in json.dumps(f) for _, f in journal)


@pytest.mark.req("AR-12", "SE-14")
def test_within_the_models_class_the_content_is_used_without_a_note() -> None:
    servers = Labelled("internal")
    planner = ask()
    c = capped(with_tools(SEARCH, disclosed=frozenset({DM})))
    r, reader, _, _ = run(event("Was steht im Vertrag D-v?"), c, planner, servers, SEARCH)
    assert reader.read == [("tool_result", servers.text)]
    assert CEILING_NOTE not in texts(r, DM)[0]


@pytest.mark.req("SE-14")
def test_a_room_below_the_content_keeps_its_own_reason() -> None:
    # Above the room's class the note on the model would be wrong: the room decides.
    secret = replace(SEARCH, data_class=DataClass.RESTRICTED)
    servers = Labelled("restricted")
    c = capped(with_tools(secret, disclosed=frozenset({DM})))
    r, _, journal, _ = run(event("Suche"), c, ask(), servers, secret)
    assert servers.calls == []
    assert CEILING_NOTE not in texts(r, DM)[0]
    assert ("turn.item_withheld", {"reason": "model_class"}) not in journal


@pytest.mark.req("AR-14")
def test_with_an_unfit_model_the_person_gets_the_fixed_notice_instead_of_an_answer() -> None:
    planner = ask()
    c = replace(with_tools(SEARCH, disclosed=frozenset({DM})), model_unfit=True)
    r, _, journal, _ = run(event("Wie viel Urlaub habe ich?"), c, planner, Servers(), SEARCH)
    assert planner.seen == []
    [answer] = texts(r, DM)
    assert answer.startswith(
        "Das eingesetzte Modell eignet sich nicht für Gespräche mit Funktionen"
    )
    assert ("turn.model_unfit", {}) in journal


@pytest.mark.req("AR-14", "FA-03")
def test_with_an_unfit_model_the_fixed_commands_still_work() -> None:
    planner = ask()
    c = replace(with_tools(SEARCH, disclosed=frozenset({DM})), model_unfit=True)
    r, *_ = run(event("Vera, wer bist du?"), c, planner, Servers(), SEARCH, reader=Reader())
    assert planner.seen == []
    [answer] = texts(r, DM)
    assert "KI-Assistant" in answer and not answer.startswith("Das eingesetzte Modell")
