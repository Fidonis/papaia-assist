"""Tools, workflows and people with the delegation `assist.tools` (ADR 0039; SE-02, SE-03, AR-05).

For a person who never gave a registry grant. A registry grant goes first, and one
that was withdrawn, ran out or was lost is not replaced by a delegation.
"""

from __future__ import annotations

import asyncio
import dataclasses
import time
from pathlib import Path
from typing import Any

import pytest
from papaia_kit.audit import validate_event
from standins.keycloak import GATE, ISSUER, StandInKeycloak
from standins.tool_rig import TAG, archive, offered_tag

from app.auth.audit import GATE_WRITER, AuditLog
from app.auth.delegations import GateDelegations, MemoryDelegationStore, binding
from app.auth.registry_grant import (
    REGISTRY,
    GateExchange,
    GrantMissingError,
    MemoryGrantStore,
    RegistryGrants,
)
from app.auth.sealed import SealedStore
from app.core.platform_tools import ToolError

EVENT, TOOLS, ROOMS = "assist.event", "assist.tools", "assist.room-check"


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Gate:
    """Both holders as `main` builds them, with a clock the test moves."""

    def __init__(self, window_s: float | None = None, kc: StandInKeycloak | None = None) -> None:
        self.ahead = 0.0
        self.kc = kc or StandInKeycloak()
        self.exchange = GateExchange(self.kc.client(), ISSUER, *GATE)
        self.sealed = SealedStore.with_new_master_key()
        self.rows = MemoryDelegationStore(clock=self.now)
        self.audit: list[dict[str, Any]] = []
        self.delegations = GateDelegations(
            self.rows,
            self.sealed,
            self.exchange,
            clock=self.now,
            audit=AuditLog(writer=GATE_WRITER, emit=self.audit.append),
        )
        self.store = MemoryGrantStore(clock=self.now).share(self.rows)
        self.grants = RegistryGrants(
            self.store,
            self.sealed,
            self.exchange,
            clock=self.now,
            window_s=window_s,
            delegations=self.delegations,
        )
        for audience in ("mcp-docs", "flow", "papaia-people"):
            self.grants.allow(audience, f"aud-{audience}")

    def now(self) -> float:
        return time.time() + self.ahead

    def delegate(self, *purposes: str) -> str:
        code = self.kc.fresh_code("anna")
        d = run(
            self.delegations.grant(
                "anna", code, "v", "http://a/cb", purposes=frozenset(purposes), max_days=30
            )
        )
        return str(d.id)

    def register(self) -> None:
        run(self.grants.grant("anna", self.kc.code_for("anna"), "v", "http://a/cb"))

    def token(self, audience: str = "mcp-docs") -> str:
        return str(run(self.grants.token("anna", audience)))

    def refused(self, audience: str = "mcp-docs") -> str:
        with pytest.raises(GrantMissingError) as exc:
            self.token(audience)
        return exc.value.code


@pytest.mark.req("SE-02", "SE-03")
@pytest.mark.parametrize("audience", ["mcp-docs", "flow", "papaia-people"])
def test_the_delegation_for_tools_gives_a_token_for_one_allowed_audience(audience: str) -> None:
    g = Gate()
    g.delegate(TOOLS)
    c = g.grants.claims(g.token(audience))
    assert (c["aud"], c["sub"], c["azp"]) == (audience, "anna", "assist-gate")


@pytest.mark.req("SE-02")
def test_an_audience_nobody_declared_and_the_registry_get_none() -> None:
    g = Gate()
    g.delegate(TOOLS)
    assert g.refused("mcp-other") == "ASSIST-GRANT-EXCHANGE"
    assert g.refused(REGISTRY) == "ASSIST-GRANT-MISSING"
    assert g.kc.exchanges == 0


@pytest.mark.req("SE-03")
@pytest.mark.parametrize("purposes", [(EVENT,), (ROOMS,), (EVENT, ROOMS)])
def test_a_delegation_for_something_else_gives_no_token_for_a_tool(
    purposes: tuple[str, ...],
) -> None:
    g = Gate()
    g.delegate(*purposes)
    assert g.refused() == "ASSIST-GRANT-MISSING" and g.kc.presented == []


@pytest.mark.req("SE-03")
@pytest.mark.parametrize("purpose", [EVENT, ROOMS])
def test_the_delegation_for_tools_serves_nothing_else(purpose: str) -> None:
    g = Gate()
    g.delegate(TOOLS)
    assert run(g.delegations.subject("anna", purpose)) is None and g.kc.presented == []


@pytest.mark.req("SE-03")
def test_a_registry_grant_goes_first() -> None:
    g = Gate()
    g.delegate(TOOLS)
    g.token()
    g.register()
    g.token()
    assert len(g.kc.presented) == 2  # noqa: PLR2004 - one token of each grant
    assert len(g.audit) == 1  # and the delegation was used only before the other came


@pytest.mark.req("SE-03", "NF-07")
@pytest.mark.parametrize("end", ["withdrawn", "withdrawn on the page", "run out", "lost"])
def test_a_registry_grant_that_ended_is_not_replaced_by_the_delegation(end: str) -> None:
    g = Gate(window_s=60 if end == "run out" else None)
    if end != "run out":
        g.delegate(TOOLS)
    delegated = set(g.kc.offline)
    g.kc.browsers.clear()  # given in another browser: a session of its own
    g.register()
    if end == "withdrawn":
        run(g.grants.revoke("anna"))
    elif end == "withdrawn on the page":  # assist-api notes it; the row is still there
        g.store.revoke("anna", REGISTRY)
    elif end == "run out":
        g.ahead = 61.0
        g.kc.fresh.clear()
        g.delegations.clock = time.time  # granted just now, so only the registry grant is over
        g.kc.fresh.add("anna")
        g.delegate(TOOLS)
    else:
        [token] = set(g.kc.offline) - delegated
        g.kc._end(token)
    for _ in range(2):  # nor at the next try
        assert g.refused() == "ASSIST-GRANT-MISSING"
    assert g.audit == []


@pytest.mark.req("SE-03", "NF-07")
def test_a_withdrawal_counts_at_once_also_for_the_token_in_memory() -> None:
    g = Gate()
    did = g.delegate(EVENT, TOOLS)
    kept = g.token()
    assert g.token() == kept and len(g.kc.presented) == 1
    assert run(g.delegations.revoke("anna", did, TOOLS))
    assert g.refused() == "ASSIST-GRANT-MISSING" and len(g.kc.presented) == 1
    assert run(g.delegations.subject("anna", EVENT))  # the other purpose stays


@pytest.mark.req("SE-03")
def test_a_withdrawal_during_the_exchange_hands_out_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    g = Gate()
    did = g.delegate(TOOLS)
    exchange = g.exchange._exchange

    async def slow(subject: str, target: str) -> str:
        raw = await exchange(subject, target)
        await g.delegations.revoke("anna", did, TOOLS)
        return raw

    monkeypatch.setattr(g.exchange, "_exchange", slow)
    assert g.refused() == "ASSIST-GRANT-MISSING"


@pytest.mark.req("SE-03")
def test_a_token_in_memory_does_not_outlive_the_delegation_it_came_from() -> None:
    g = Gate()
    first, second = g.delegate(TOOLS), g.delegate(EVENT, TOOLS)
    row = g.rows.rows[first]
    g.rows.rows[first] = dataclasses.replace(row, purposes=frozenset({ROOMS, TOOLS}))
    g.token()  # the first does not open any more, so the second was used
    assert [r["object_ref"]["id"] for r in g.audit] == [second]
    assert g.token() and len(g.kc.presented) == 1  # kept while the second stands
    run(g.delegations.revoke("anna", second, TOOLS))
    assert g.refused() == "ASSIST-GRANT-MISSING"  # though the first is still listed


@pytest.mark.req("SE-03")
def test_a_withdrawal_during_the_exchange_counts_also_beside_another_delegation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    g = Gate()
    first, second = g.delegate(TOOLS), g.delegate(EVENT, TOOLS)
    exchange = g.exchange._exchange

    async def slow(subject: str, target: str) -> str:
        raw = await exchange(subject, target)
        await g.delegations.revoke("anna", first)
        return raw

    with monkeypatch.context() as m:
        m.setattr(g.exchange, "_exchange", slow)
        assert g.refused() == "ASSIST-GRANT-MISSING"
    assert g.token()  # the next call uses the other one
    assert [r["object_ref"]["id"] for r in g.audit] == [first, second]


@pytest.mark.req("SE-03")
def test_a_delegation_given_under_the_older_text_is_none_for_tools() -> None:
    g = Gate()
    did = g.delegate(EVENT, TOOLS)
    # As 0.1.0 stored it: sealed without the number of the text.
    [row] = g.rows.rows.values()
    token = run(g.delegations.sessions.open(row.held()))
    sealed = run(g.delegations.sessions.seal(did, "anna", binding(row.purposes, 1), token))
    g.rows.rows[did] = dataclasses.replace(row, wording=1, sealed=sealed)
    assert g.refused() == "ASSIST-GRANT-MISSING"
    assert run(g.delegations.subject("anna", EVENT))  # what she agreed to still works
    # Raising the number in the database does not open it.
    g.rows.rows[did] = dataclasses.replace(g.rows.rows[did], wording=2)
    assert g.refused() == "ASSIST-GRANT-MISSING"


@pytest.mark.req("SE-03")
def test_where_an_approval_lasts_hours_the_delegation_for_tools_lasts_no_longer() -> None:
    g = Gate(window_s=8 * 3600.0)  # the profile kritis
    g.delegate(EVENT, TOOLS)
    assert g.token()
    g.ahead = 8 * 3600.0 + 1
    assert g.refused() == "ASSIST-GRANT-MISSING"
    assert run(g.delegations.subject("anna", EVENT))


@pytest.mark.req("AR-08", "SE-04")
def test_every_redemption_is_one_row_with_its_purpose_and_no_token() -> None:
    g = Gate()
    did = g.delegate(EVENT, TOOLS)
    raw = g.token()
    run(g.delegations.subject("anna", EVENT))
    assert [r["catalog_id"] for r in g.audit] == [TOOLS, EVENT]
    for row in g.audit:
        validate_event(row)
        assert row["event"] == "delegation_redeemed" and row["sub"] == "anna"
        assert row["object_ref"] == {"type": "delegation", "id": did}
        assert not any(t in str(row) for t in [raw, *g.kc.sessions])


@pytest.mark.req("AR-08", "SE-03")
def test_a_lost_delegation_leaves_a_row_of_its_own() -> None:
    g = Gate()
    did, other = g.delegate(EVENT), g.delegate(ROOMS)  # one browser, one session
    g.kc._end(next(iter(g.kc.offline)))
    assert run(g.delegations.subject("anna", EVENT)) is None
    assert {r["object_ref"]["id"] for r in g.audit} == {did, other}
    for row in g.audit:
        validate_event(row)
        assert (row["event"], row["operation"]) == ("delegation_revoked", "delegation.lost")
    run(g.delegations.revoke("anna", g.delegate(EVENT)))
    assert len(g.audit) == 2  # noqa: PLR2004 - hers is written by assist-api


@pytest.mark.req("SE-03")
def test_a_person_who_left_has_no_delegation_for_tools_any_more() -> None:
    g = Gate()
    g.delegate(EVENT, TOOLS)
    run(g.grants.leave("anna"))
    assert g.refused() == "ASSIST-GRANT-MISSING"
    assert run(g.delegations.list("anna")) == [] and not g.kc.offline


@pytest.mark.req("AR-05", "SE-02", "SE-03")
def test_a_writing_tool_still_needs_its_confirmation_with_the_delegation(tmp_path: Path) -> None:
    r = archive(tmp_path)
    g = Gate(kc=r.kc)
    g.delegate(TOOLS)
    r.link.grants = g.grants

    def written() -> list[str]:
        return [sub for sub, tool, _ in r.docs.calls if tool == "set_tag"]

    offer = offered_tag(r, "anna")
    call = ("anna", offer["server"], "set_tag", offer["pin"], TAG)
    with pytest.raises(ToolError) as exc:  # the direct way is for reading tools only
        run(r.core.tool_call(*call))
    assert exc.value.code == "ASSIST-TOOLS-CONFIRM"
    card = run(r.core.tool_prepare(*call))
    assert written() == []
    assert run(r.core.tool_confirm("anna", card["card"]))["outcome"] == "done"
    assert written() == ["anna"] and [row["catalog_id"] for row in g.audit] == [TOOLS]
