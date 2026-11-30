"""Service identities with narrow roles (SE-05, T-04) and map entries (FA-45).

The map side of T-04 and of `find_agent` is checked against a stand-in of the
map's role trimming, not on a live map; proposal knowledge-map 0001 is open.
"""

from __future__ import annotations

import pytest

from app.auth.service_identity import IdentityError, RoleGrants, client_for
from app.core.governance import Chain
from app.knowledge.entries import enabled, entry, visible_to


@pytest.mark.req("SE-05")
def test_team_assistant_gets_its_own_narrow_client() -> None:
    c = client_for("empfang", "function:empfang")
    assert c["clientId"] == "assist-svc-empfang"
    assert c["serviceAccountsEnabled"] is True
    assert c["fullScopeAllowed"] is False
    assert c["standardFlowEnabled"] is False
    assert c["defaultClientScopes"] == []
    with pytest.raises(IdentityError):
        client_for("mira", "person:anna")


@pytest.mark.req("SE-05", "T-04")
@pytest.mark.parametrize("role", ["admin", "*", "user", "src:*", "realm-admin", "offline_access"])
def test_broad_roles_are_refused(role: str) -> None:
    g = RoleGrants(Chain(), {role: "dora"})
    with pytest.raises(IdentityError) as err:
        g.request("empfang", role, by="dora")
    assert err.value.code == "ASSIST-IDENTITY-BROAD-ROLE"


@pytest.mark.req("SE-05", "T-04")
def test_role_needs_owner_and_second_person() -> None:
    chain = Chain()
    g = RoleGrants(chain, {"src:wiki-vertrieb": "dora"})
    with pytest.raises(IdentityError):
        g.request("empfang", "src:wiki-vertrieb", by="erik")
    g.request("empfang", "src:wiki-vertrieb", by="dora")
    with pytest.raises(IdentityError):
        g.confirm("empfang", "src:wiki-vertrieb", by="dora")
    assert g.roles("empfang") == frozenset()
    g.confirm("empfang", "src:wiki-vertrieb", by="erik")
    assert g.roles("empfang") == {"src:wiki-vertrieb"}
    assert chain.entries[-1].kind == "role.granted"


@pytest.mark.req("FA-45")
def test_map_entries_are_off_until_the_proposal_is_accepted() -> None:
    assert enabled({}) is False
    assert enabled({"ASSIST_KM_PROVIDER": "on"}) is True


@pytest.mark.req("FA-45", "AR-11")
def test_assistant_is_found_only_with_matching_roles() -> None:
    e = entry(
        "empfang",
        display="Empfang",
        topics=["Anfragen"],
        roles=["team:empfang"],
        endpoint="https://assist.example.test/a2a/empfang",
    )
    assert e["kind"] == "agent"
    assert visible_to([e], frozenset({"team:empfang", "user"})) == ["assist:empfang"]
    assert visible_to([e], frozenset({"user"})) == []
    with pytest.raises(ValueError):
        entry("x", display="X", topics=[], roles=[], endpoint="https://x")
