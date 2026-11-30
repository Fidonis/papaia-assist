"""A room of 25 under the limit of rights checks per room and minute (ASS-22-A11).

The fixture of ASS-22-A12: 25 members with the delegation `assist.room-check`,
the asker's search finds 20 hits, 5 of them every member may see. The gate
asks one collective `check_access` per further member and question. With the
limit set below the calls the question needs, the room gets public content
only (procedure 3): no delegation is redeemed, no token exchanged, no
member's check is sent.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Coroutine
from typing import Any

import pytest
from standins.room_checks import SharedTallies

from app.core.content import DataClass
from app.core.platform_tools import Operation, RoomContext
from app.core.room_checks import PURPOSE, RoomCheckLimit
from app.core.room_rights import MEMBERS_MAX
from app.services.gate_rooms import DelegatedCheck, room_result

CID = "0193c1a2-7b3e-7c4d-8e5f-0a1b2c3d4e5f"
ROOM = "web:room:" + "c" * 32
OTHERS = tuple(f"p{i:02d}" for i in range(MEMBERS_MAX - 1))
HITS = [{"type": "document", "id": f"d{i:02d}", "snippet": f"[D{i:02d}]"} for i in range(20)]
SHARED = {h["id"] for h in HITS[:5]}
PUBLIC = {"type": "document", "id": "d-pub", "public": True, "snippet": "[D-pub]"}


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


class Delegations:
    def __init__(self) -> None:
        self.asked: list[str] = []

    async def offline(self, person: str, purpose: str) -> str | None:
        self.asked.append(person)
        return f"off-{person}"


class Exchange:
    def __init__(self) -> None:
        self.steps: list[str] = []

    async def step(
        self, offline: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, float]:
        self.steps.append(person)
        return f"tok-{person}", 0.0


class Archive:
    """`check_access` of the archive: each member sees the five shared hits and one more."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str, str]] = []

    async def call_tool(  # noqa: PLR0913 - the call as the gate makes it
        self,
        token: str,
        name: str,
        args: dict[str, Any],
        extra: Any = None,
        *,
        correlation_id: str = "",
        purpose: str = "",
    ) -> dict[str, Any]:
        del extra
        assert name == "check_access"
        self.calls.append((token, args, correlation_id, purpose))
        member = token.removeprefix("tok-")
        mine = SHARED | {f"d{10 + int(member[1:]) % 10:02d}"}
        rows = [{**r, "allowed": r["id"] in mine} for r in args["resources"]]
        return {"content": [], "structuredContent": {"results": rows}}


class Op:
    rights_check = "server_and_check_access"


def _op() -> Operation:
    return Operation(
        name="search_documents",
        titles={"de": "Suchen", "en": "Search"},
        effect="read",
        data_class=DataClass.CONFIDENTIAL,
        input_schema={"type": "object"},
        pin="sha256:x",
        offerable=True,
        rights_check="server_and_check_access",
    )


def ask(
    per_minute: int, store: SharedTallies | None = None
) -> tuple[Any, Delegations, Exchange, Archive]:
    d, x, a = Delegations(), Exchange(), Archive()
    check = DelegatedCheck(d, x, a, audience="mcp-docs", scope="", correlation_id=CID)
    limit = RoomCheckLimit(store or SharedTallies(), per_minute, clock=lambda: 1_800_000_000.0)
    result = {"structuredContent": {"items": [*HITS, PUBLIC]}}
    room = RoomContext("group", OTHERS, MEMBERS_MAX)

    async def budget(calls: int) -> bool:
        return await limit.take(ROOM, calls)

    out = run(room_result(result, room, _op(), check, budget=budget))
    return out, d, x, a


@pytest.mark.req("SE-11", "SE-02")
def test_ass_22_a11_a_room_of_25_asks_one_check_per_member_and_question() -> None:
    """ASS-22-A11: 25 members, 20 hits: exactly one collective `check_access` per member."""
    out, d, x, a = ask(240)
    assert [t.removeprefix("tok-") for t, *_ in a.calls] == list(OTHERS)
    assert d.asked == list(OTHERS) and x.steps == list(OTHERS)
    assert all(len(args["resources"]) == len(HITS) for _, args, *_ in a.calls)
    kept = {i["id"] for i in json.loads(out.text)["items"]}
    assert kept == SHARED | {"d-pub"}
    assert (out.procedure, out.limited, out.checked) == ("check_access", False, len(OTHERS))


@pytest.mark.req("SE-11", "SE-12")
def test_ass_22_a11_below_the_needed_calls_the_room_gets_public_content_only() -> None:
    """ASS-22-A11: limit 23 for 24 checks: public only, the limit noted, no member read."""
    out, d, x, a = ask(len(OTHERS) - 1)
    assert json.loads(out.text) == {"items": [PUBLIC]}
    assert (out.procedure, out.limited, out.checked) == ("public_only", True, 0)
    assert out.withheld and out.room_safe
    # Nobody's delegation redeemed, no token exchanged, nothing sent with a member's token.
    assert d.asked == [] and x.steps == [] and a.calls == []


@pytest.mark.req("SE-11")
def test_ass_22_a11_the_next_question_of_a_full_room_falls_back_within_the_minute() -> None:
    """ASS-22-A11: room of 25, limit 48: two questions are checked, the third falls back."""
    store = SharedTallies()
    first, *_ = ask(48, store)
    second, *_ = ask(48, store)
    third, d, _, a = ask(48, store)
    assert (first.limited, second.limited, third.limited) == (False, False, True)
    assert third.procedure == "public_only" and d.asked == [] and a.calls == []


@pytest.mark.req("SE-11", "AR-16")
def test_ass_22_a13_every_check_of_the_room_carries_the_questions_id_and_purpose() -> None:
    """ASS-22-A13: each member's `check_access` names the question and `rights_check`."""
    _, _, _, a = ask(240)
    assert {(cid, purpose) for *_, cid, purpose in a.calls} == {(CID, PURPOSE)}
    assert PURPOSE == "rights_check"


@pytest.mark.req("SE-11")
def test_a_room_without_closed_hits_takes_nothing_from_the_limit() -> None:
    store = SharedTallies()
    d, x, a = Delegations(), Exchange(), Archive()
    check = DelegatedCheck(d, x, a, audience="mcp-docs", scope="", correlation_id=CID)
    limit = RoomCheckLimit(store, 1, clock=lambda: 1_800_000_000.0)

    async def budget(calls: int) -> bool:
        return await limit.take(ROOM, calls)

    room = RoomContext("group", OTHERS, MEMBERS_MAX)
    only_public = {"structuredContent": {"items": [PUBLIC]}}
    out = run(room_result(only_public, room, Op(), check, budget=budget))
    assert out is not None
    assert (out.limited, out.checked) == (False, 0) and store.rows == [] and a.calls == []
