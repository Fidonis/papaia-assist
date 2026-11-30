"""assist-gate's part of group rooms: the people lookup and the rights check per member.

The lookup asks the core's people service with the person's own token for the
one audience `papaia-people`, exact names or mail addresses only (RE-51). The
rights check of a room (procedure 2, sicherheit 2.4) redeems each further
member's own delegation `assist.room-check`, exchanges it for the source's one
audience and asks `check_access` once; no other token, no read, nothing kept.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from app.core.content import DataClass
from app.core.platform_tools import Operation, RoomContext, ToolError, placeholder
from app.services.gate_link import GateClient
from app.services.gate_rooms import (
    PEOPLE_AUDIENCE,
    DelegatedCheck,
    PeopleLink,
    people_routes,
    room_result,
)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Delegations:
    def __init__(self, held: dict[str, str]) -> None:
        self.held = held
        self.asked: list[tuple[str, str]] = []

    async def offline(self, person: str, purpose: str) -> str | None:
        self.asked.append((person, purpose))
        return self.held.get(person)


class Exchange:
    def __init__(self) -> None:
        self.steps: list[tuple[str, str, str, str]] = []

    async def step(
        self, offline: str, person: str, target: str, scope: str = ""
    ) -> tuple[str, float]:
        self.steps.append((offline, person, target, scope))
        return f"tok-{person}-{target}", 0.0


class Mcp:
    def __init__(self, rights: dict[str, set[str]]) -> None:
        self.rights = rights
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.answer: dict[str, Any] | None = None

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
        del extra, correlation_id, purpose
        self.calls.append((token, name, args))
        if self.answer is not None:
            return self.answer
        person = token.split("-")[1]
        results = [
            {**r, "allowed": r["id"] in self.rights.get(person, set())} for r in args["resources"]
        ]
        return {"content": [], "structuredContent": {"results": results}}


def check(held: dict[str, str] | None = None) -> tuple[DelegatedCheck, Delegations, Exchange, Mcp]:
    d = Delegations(held if held is not None else {"ben": "off-ben", "cem": "off-cem"})
    x = Exchange()
    m = Mcp({"ben": {"d-alle", "d-ab"}, "cem": {"d-alle"}})
    c = DelegatedCheck(d, x, m, audience="mcp-docs", scope="aud-mcp-docs", correlation_id=CID)
    return c, d, x, m


CID = "0193c1a2-7b3e-7c4d-8e5f-0a1b2c3d4e5f"
RES = (("document", "d-alle"), ("document", "d-ab"), ("document", "d-a"))


@pytest.mark.req("SE-02", "SE-11")
def test_each_member_is_checked_with_the_own_delegation_for_one_audience() -> None:
    # ASS-22-A7: exactly one person and one audience per request, no service account.
    # ASS-22-A9: with the tokens of ben and cem only `check_access` is sent, never
    # a read; its answer is an allow list without content.
    c, d, x, m = check()
    assert run(c("ben", RES)) == frozenset(RES[:2])
    assert run(c("cem", RES)) == frozenset(RES[:1])
    assert d.asked == [("ben", "assist.room-check"), ("cem", "assist.room-check")]
    assert x.steps == [
        ("off-ben", "ben", "mcp-docs", "aud-mcp-docs"),
        ("off-cem", "cem", "mcp-docs", "aud-mcp-docs"),
    ]
    assert [(t, n) for t, n, _ in m.calls] == [
        ("tok-ben-mcp-docs", "check_access"),
        ("tok-cem-mcp-docs", "check_access"),
    ]
    assert m.calls[0][2] == {
        "resources": [{"type": t, "id": i} for t, i in RES],
        "right": "read",
    }


@pytest.mark.req("SE-11")
def test_a_member_without_the_delegation_is_not_checked_at_all() -> None:
    # ASS-22-A5 and ASS-22-A10: no consent, no call, nothing from the source.
    c, _, x, m = check({"ben": "off-ben"})
    assert run(c("cem", RES)) is None
    assert x.steps == [] and m.calls == []


@pytest.mark.req("SE-11")
@pytest.mark.parametrize(
    "answer",
    [
        {"content": [], "structuredContent": {"results": "all"}},
        {"content": [], "structuredContent": {}},
        {"content": [], "isError": True, "structuredContent": {"results": []}},
        {"content": [], "structuredContent": {"results": [{"type": "document", "id": "d-a"}]}},
    ],
)
def test_an_answer_that_is_not_the_contracts_allows_nothing(answer: dict[str, Any]) -> None:
    c, _, _, m = check()
    m.answer = answer
    assert run(c("ben", RES)) is None


def _op(rights_check: str) -> Operation:
    return Operation(
        name="search_documents",
        titles={"de": "Suchen", "en": "Search"},
        effect="read",
        data_class=DataClass.CONFIDENTIAL,
        input_schema={"type": "object"},
        pin="sha256:x",
        offerable=True,
        rights_check=rights_check,
    )


ITEMS = [
    {"type": "document", "id": "d-alle", "title": "Vertrag", "snippet": "[D-alle]"},
    {"type": "document", "id": "d-ab", "title": "Frist", "snippet": "[D-ab]"},
    {"type": "document", "id": "d-a", "title": "Notiz", "snippet": "[D-a]"},
]
RESULT = {
    "content": [{"type": "text", "text": "[D-alle] [D-ab] [D-a]"}],
    "structuredContent": {"items": ITEMS},
}


@pytest.mark.req("SE-11", "SE-12")
def test_a_group_rooms_result_keeps_only_what_every_member_may_see() -> None:
    # ASS-22-A1 in the gate: anna's hits, ben and cem checked; only D-alle remains,
    # neither the text of the server nor any dropped hit goes on.
    c, *_ = check()
    room = RoomContext("group", ("ben", "cem"), 3)
    out = run(room_result(RESULT, room, _op("server_and_check_access"), c))
    assert out.room_safe and out.withheld
    assert "[D-alle]" in out.text and "[D-ab]" not in out.text and "[D-a]" not in out.text
    assert json.loads(out.text) == {"items": ITEMS[:1]}


@pytest.mark.req("SE-11", "SE-12")
def test_a_room_context_with_unlisted_members_keeps_public_items_only() -> None:
    # The context counts three members but names only ben besides the asker.
    c, *_ = check()
    out = run(
        room_result(RESULT, RoomContext("group", ("ben",), 3), _op("server_and_check_access"), c)
    )
    assert out.procedure == "public_only" and out.withheld
    assert json.loads(out.text) == {"items": []}


@pytest.mark.req("SE-11")
def test_without_the_room_check_a_room_with_an_unknown_member_gets_nothing() -> None:
    # ASS-22-A6: a member without a person is a placeholder; nothing non-public.
    c, *_ = check()
    room = RoomContext("group", ("ben", placeholder("@gast:extern")), 3)
    out = run(room_result(RESULT, room, _op("server_and_check_access"), c))
    assert json.loads(out.text) == {"items": []} and out.withheld


@pytest.mark.req("SE-11")
def test_a_tool_without_a_declared_procedure_is_refused_in_a_group_room() -> None:
    # ASS-22-A8: the gate stops before the call; the direct room is unchanged.
    c, *_ = check()
    room = RoomContext("group", ("ben",), 2)
    with pytest.raises(ToolError) as exc:
        run(room_result(None, room, _op("server"), c))
    assert exc.value.code == "ASSIST-TOOLS-ROOM"
    assert run(room_result(RESULT, RoomContext("direct"), _op("server"), c)) is None


# -- people lookup ---------------------------------------------------------------


class Grants:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    async def token(self, person: str, audience: str = "") -> str:
        self.asked.append((person, audience))
        return f"tok-{person}"


def people(answer: httpx.Response) -> tuple[PeopleLink, Grants, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer

    g = Grants()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://people:8080")
    return PeopleLink(http, g), g, seen


@pytest.mark.req("SE-02")
def test_the_lookup_asks_with_the_persons_token_for_members_with_the_role() -> None:
    hit = {"people": [{"sub": "ben", "display_name": "Ben Berg"}]}
    link, g, seen = people(httpx.Response(200, json=hit))
    assert run(link.lookup("anna", "Ben Berg")) == [{"sub": "ben", "display_name": "Ben Berg"}]
    assert g.asked == [("anna", PEOPLE_AUDIENCE)]
    [req] = seen
    assert req.url.path == "/v1/people/lookup"
    assert dict(req.url.params) == {"q": "Ben Berg", "role": "assist-member"}
    assert req.headers["authorization"] == "Bearer tok-anna"


@pytest.mark.req("SE-02")
@pytest.mark.parametrize("q", ["", "B", "Be*", "%", "x" * 255, "Ben\nBerg"])
def test_a_partial_or_malformed_query_is_refused_before_any_call(q: str) -> None:
    link, g, seen = people(httpx.Response(200, json={"people": []}))
    with pytest.raises(ToolError) as exc:
        run(link.lookup("anna", q))
    assert exc.value.code == "ASSIST-ROOM-QUERY"
    assert g.asked == [] and seen == []


@pytest.mark.req("SE-02")
@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (429, {"error": "rate_limited"}, "ASSIST-ROOM-BUSY"),
        (403, {"error": "client_not_paired"}, "ASSIST-ROOM-LOOKUP"),
        (200, {"people": [{"sub": "../x", "display_name": "X"}]}, "ASSIST-ROOM-LOOKUP"),
        (200, {"people": "ben"}, "ASSIST-ROOM-LOOKUP"),
    ],
)
def test_refusals_and_odd_answers_become_codes(status: int, body: Any, code: str) -> None:
    link, _, _ = people(httpx.Response(status, json=body))
    with pytest.raises(ToolError) as exc:
        run(link.lookup("anna", "Ben Berg"))
    assert exc.value.code == code


@pytest.mark.req("SE-56")
def test_the_gate_route_takes_exactly_person_and_query() -> None:
    hit = {"people": [{"sub": "ben", "display_name": "Ben Berg"}]}
    link, _, _ = people(httpx.Response(200, json=hit))

    def refused(code: str, status: int) -> Any:
        return (code, status)

    [(path, handle)] = people_routes(link, refused).items()
    assert path == "/internal/people/lookup"
    assert run(handle({"person": "anna", "q": "Ben Berg", "role": "x"})) == (
        "ASSIST-GATE-REQUEST",
        400,
    )
    r = run(handle({"person": "anna", "q": "Ben Berg"}))
    assert r.status_code == 200 and json.loads(r.body) == hit


def _api_side(answer: httpx.Response | Exception) -> GateClient:
    def gate(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    http = httpx.AsyncClient(transport=httpx.MockTransport(gate), base_url="http://gate")
    return GateClient(http, caller="assist-api", secret="whsec_" + "QkJC" * 8)


@pytest.mark.req("SE-56")
@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (httpx.ConnectError("down"), "ASSIST-ROOM-LOOKUP"),
        (httpx.Response(502, text="<html>bad gateway</html>"), "ASSIST-ROOM-LOOKUP"),
        (httpx.Response(429, json={"code": "ASSIST-ROOM-BUSY"}), "ASSIST-ROOM-BUSY"),
        (httpx.Response(422, json={"code": "ASSIST-ROOM-QUERY"}), "ASSIST-ROOM-QUERY"),
        (httpx.Response(403, json={"code": "ASSIST-GATE-CALLER"}), "ASSIST-ROOM-LOOKUP"),
        (httpx.Response(200, json=["ben"]), "ASSIST-ROOM-LOOKUP"),
        (httpx.Response(200, json={"people": [{"sub": "ben"}]}), "ASSIST-ROOM-LOOKUP"),
    ],
)
def test_the_api_side_of_the_lookup_fails_only_with_a_code_of_the_page(
    answer: httpx.Response | Exception, code: str
) -> None:
    with pytest.raises(ToolError) as exc:
        run(_api_side(answer).people_lookup("anna", "Ben Berg"))
    assert exc.value.code == code


@pytest.mark.req("SE-56")
def test_the_api_side_of_the_lookup_keeps_only_sub_and_name() -> None:
    found = {"people": [{"sub": "ben", "display_name": "Ben Berg", "email": "b@example.org"}]}
    out = run(_api_side(httpx.Response(200, json=found)).people_lookup("anna", "Ben Berg"))
    assert out == [{"sub": "ben", "display_name": "Ben Berg"}]
