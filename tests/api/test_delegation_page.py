"""The grant page of the holder assist-gate, target `assistant:delegation` (F-ASS-07, RE-80).

The card shows the purposes in plain words, no line for Flow; the person
signs in again exactly once (code flow with PKCE, `prompt=login`,
`max_age=300`) and comes back with `303` to the page they came from, only an
own path of the platform hosts in the catalog, with the receipt
"Vollmacht erteilt bis <Datum>." The date is today plus the maximum age the
platform catalog publishes, never a number of the code.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from papaia_kit.audit import validate_event

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.delegation_flow import COOKIE, DelegationFlow
from app.api.state import Installation
from app.auth.audit import AuditLog
from app.auth.platform_catalog import CatalogFile
from app.core.occasions import Condition, Occasion
from app.core.reminders import MemoryReminders
from app.ops.erasure import post_restore

from .asgi import Client

VECTORS = json.loads(
    (Path(__file__).resolve().parents[1] / "data" / "from_vectors.json").read_text("utf-8")
)
NOW = datetime(2026, 11, 22, 10, 0, tzinfo=UTC)
TOKENS = {
    "t-anna": Caller("anna", frozenset({"assist-member"})),
    "t-bert": Caller("bert", frozenset({"assist-member"})),
}
DE = {"Accept-Language": "de"}


def did(n: int) -> str:
    """Delegation ids of the gate are 32 hex digits."""
    return f"{n:032x}"


def session(person: str = "anna", **extra: str) -> dict[str, str]:
    jar = "assist_csrf=c1"
    if "flow" in extra:
        jar += f"; {COOKIE}={extra.pop('flow')}"
    return {"Authorization": f"Bearer t-{person}", "Cookie": jar, **extra}


class StandInGate:
    """assist-gate's calls for delegations, as assist-api sees them."""

    def __init__(self) -> None:
        self.granted: list[dict[str, Any]] = []
        self.revoked: list[tuple[str, str, str]] = []
        self.fail = False

    async def delegation_grant(
        self,
        person: str,
        code: str,
        verifier: str,
        redirect_uri: str,
        *,
        purposes: list[str],
        max_days: int,
    ) -> dict[str, Any]:
        if self.fail:
            raise PermissionError("identity provider unreachable")
        start = NOW.timestamp()
        self.granted.append(
            {
                "person": person,
                "code": code,
                "verifier": verifier,
                "redirect_uri": redirect_uri,
                "purposes": sorted(purposes),
                "max_days": max_days,
            }
        )
        return {
            "id": did(len(self.granted)),
            "purposes": sorted(purposes),
            "granted_at": start,
            "expires_at": start + max_days * 86_400,
        }

    async def delegation_list(self, person: str) -> list[dict[str, Any]]:
        return [
            {"id": did(i + 1), "purposes": g["purposes"], "granted_at": 1.0, "expires_at": 2.0}
            for i, g in enumerate(self.granted)
            if g["person"] == person
        ]

    async def delegation_revoke(self, person: str, delegation_id: str, purpose: str) -> bool:
        mine = {d["id"] for d in await self.delegation_list(person)}
        if delegation_id not in mine:
            return False
        self.revoked.append((person, delegation_id, purpose))
        return True


def write_catalog(path: Path, **top: Any) -> None:
    path.write_text(json.dumps({**VECTORS["catalog"], **top}), encoding="utf-8")
    stamp = path.stat().st_mtime_ns + 1_000_000
    os.utime(path, ns=(stamp, stamp))


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Client, StandInGate, Path, list[dict[str, Any]]]:
    path = tmp_path / "services.json"
    write_catalog(path)
    gate, rows = StandInGate(), list[dict[str, Any]]()
    flow = DelegationFlow(
        gate,
        issuer="https://auth.example.org/realms/papaia",
        client_id="assist-gate",
        public_url="https://assistant.example.org",
        catalog=CatalogFile(path),
        audit=AuditLog(emit=rows.append),
        now=lambda: NOW,
    )
    app = create_app(Installation(delegation=flow), StaticVerifier(TOKENS))
    return Client(app), gate, path, rows


def start(c: Client, return_to: str, purposes: tuple[str, ...] = ("event", "tools")) -> Any:
    form: dict[str, Any] = {"csrf": "c1", "return_to": return_to, "action": "grant"}
    form["purpose"] = list(purposes)
    r = c.post("/delegation", headers=session(), data=form)
    assert r.status_code == 303, r.text
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    flow = r.headers["set-cookie"].split(f"{COOKIE}=", 1)[1].split(";", 1)[0]
    return r, q, flow


def back(c: Client, q: dict[str, str], flow: str, person: str = "anna") -> Any:
    return c.get(
        f"/delegation/callback?state={q['state']}&code=code-1", headers=session(person, flow=flow)
    )


@pytest.mark.req("SE-03", "AR-18")
def test_the_card_shows_the_purposes_in_plain_words_and_no_line_for_flow(setup: Any) -> None:
    c, *_ = setup
    page = c.get("/delegation?return_to=me:reminders:-", headers=session(**DE))
    assert page.status_code == 200
    text = page.text
    assert "Vollmacht für Assistant" in text
    for sentence in (
        "Erinnerungen bei Eingang prüfen",
        "Funktionen und Abläufe im Gespräch mit Ihren Rechten für Sie nutzen und"
        " Verweise in Erinnerungen prüfen",
        "In Räumen prüfen, was Sie sehen dürfen",
        "Zur Bestätigung geben Sie Ihr Kennwort erneut ein.",
        "Die Vollmacht für Ihre Abläufe erteilen Sie in Flow.",
    ):
        assert sentence in text
    assert 'value="event" checked' in text
    # Never preset: they reach further, so the person ticks them.
    assert 'value="tools">' in text and 'value="room-check">' in text
    for technical in ("flow.run", "assist.event", "assist.tools", "assist.room-check"):
        assert technical not in text
    assert "https://flow.example.org/delegation?return_to=me:reminders:-" in text
    assert 'name="return_to" value="me:reminders:-"' in text


@pytest.mark.req("SE-03", "SE-02")
def test_the_grant_asks_for_a_fresh_sign_in_with_pkce_at_the_gate(setup: Any) -> None:
    c, *_ = setup
    r, q, flow = start(c, "me:delegations:-")
    url = urlparse(r.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == (
        "https://auth.example.org/realms/papaia/protocol/openid-connect/auth"
    )
    assert q["client_id"] == "assist-gate" and q["response_type"] == "code"
    assert q["prompt"] == "login" and q["max_age"] == "300"
    assert q["code_challenge_method"] == "S256" and len(q["code_challenge"]) == 43
    assert set(q["scope"].split()) == {"openid", "offline_access"}
    assert q["redirect_uri"] == "https://assistant.example.org/delegation/callback"
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Path=/delegation" in cookie and "Secure" in cookie
    assert "me:delegations" not in flow  # signed and encoded, not plain state


@pytest.mark.req("SE-03")
def test_return_to_my_area_keeps_its_address_and_shows_the_receipt(setup: Any) -> None:
    c, gate, _, _ = setup
    _, q, flow = start(c, "me:reminder:01JD8Z5Q4W2C9V3XKZ7M0N6B1R")
    r = back(c, q, flow)
    assert r.status_code == 303
    until = (NOW + timedelta(days=180)).date().isoformat()
    assert r.headers["location"] == (
        "https://portal.example.org/me/reminders/01JD8Z5Q4W2C9V3XKZ7M0N6B1R"
        f"?delegation_until={until}"
    )
    [g] = gate.granted
    assert g["person"] == "anna" and g["code"] == "code-1" and g["max_days"] == 180
    assert g["purposes"] == ["assist.event", "assist.tools"]
    assert g["redirect_uri"] == "https://assistant.example.org/delegation/callback"
    assert f"{COOKIE}=" in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]


@pytest.mark.req("SE-03")
def test_a_changed_lifetime_setting_changes_the_receipt_date(setup: Any) -> None:
    c, gate, path, _ = setup
    write_catalog(path, delegations={"idle_days": 365, "max_days": 365})
    _, q, flow = start(c, "assistant:home:-")
    r = back(c, q, flow)
    until = (NOW + timedelta(days=365)).date().isoformat()
    assert r.headers["location"] == f"https://assistant.example.org/?delegation_until={until}"
    assert gate.granted[0]["max_days"] == 365
    page = c.get(f"/chat?delegation_until={until}", headers=session(**DE))
    assert "Vollmacht erteilt bis 22.11.2027." in page.text


@pytest.mark.req("SE-03")
@pytest.mark.parametrize(
    "value",
    ["https://evil.example.org/", "//evil.example.org", "unbekannt:x:1", "flow:task:a/b", ""],
)
def test_a_foreign_return_to_is_discarded(setup: Any, value: str) -> None:
    c, *_ = setup
    page = c.get("/delegation", params={"return_to": value}, headers=session())
    assert page.status_code == 200 and "evil" not in page.text
    assert 'name="return_to" value=""' in page.text
    _, q, flow = start(c, value)
    r = back(c, q, flow)
    assert r.status_code == 303 and r.headers["location"].startswith("/?delegation_until=")


@pytest.mark.req("SE-03")
def test_cancel_and_refusal_return_without_a_receipt(setup: Any) -> None:
    c, gate, _, _ = setup
    r = c.post(
        "/delegation",
        headers=session(),
        data={"csrf": "c1", "return_to": "me:delegations:-", "action": "cancel"},
    )
    assert r.status_code == 303
    assert r.headers["location"] == "https://portal.example.org/me/delegations"
    _, q, flow = start(c, "me:delegations:-")
    refused = c.get(
        f"/delegation/callback?state={q['state']}&error=access_denied",
        headers=session(flow=flow),
    )
    assert refused.status_code == 303
    assert refused.headers["location"] == "https://portal.example.org/me/delegations"
    assert gate.granted == []


@pytest.mark.req("SE-03")
def test_a_refused_sign_in_says_that_nothing_was_granted(setup: Any) -> None:
    c, gate, _, _ = setup
    _, q, flow = start(c, "me:delegations:-")
    r = c.get(
        f"/delegation/callback?state={q['state']}&error=invalid_scope"
        "&error_description=Invalid+scopes%3A+<b>x</b>",
        headers=session(flow=flow, **DE),
    )
    assert r.status_code == 403 and "location" not in r.headers
    assert "Die Vollmacht konnte nicht erteilt werden." in r.text
    assert "Invalid scopes" not in r.text  # nothing of the provider's text
    assert "assist_delegation=" in r.headers["set-cookie"]  # the flow is over
    assert gate.granted == []


@pytest.mark.req("SE-03", "SE-56")
@pytest.mark.parametrize(
    ("form", "status"),
    [
        ({"csrf": "wrong", "action": "grant", "purpose": ["event"]}, 403),
        ({"csrf": "c1", "action": "grant", "purpose": ["event"], "extra": "1"}, 422),
        ({"csrf": "c1", "action": "grant", "purpose": ["flow.run"]}, 422),
        ({"csrf": "c1", "action": "grant", "purpose": ["assist.event"]}, 422),
        ({"csrf": "c1", "action": "grant"}, 422),
        ({"csrf": "c1", "action": "grant", "purpose": ["event", "event"]}, 422),
        ({"csrf": "c1", "action": "other", "purpose": ["event"]}, 422),
        ({"csrf": "c1", "action": "grant", "purpose": ["event"], "return_to": "x" * 300}, 422),
    ],
)
def test_a_form_the_rules_do_not_allow_starts_nothing(
    setup: Any, form: dict[str, Any], status: int
) -> None:
    c, *_ = setup
    r = c.post("/delegation", headers=session(), data=form)
    assert r.status_code == status and "location" not in r.headers


@pytest.mark.req("SE-56")
def test_the_page_takes_only_its_own_parameter(setup: Any) -> None:
    c, *_ = setup
    assert (
        c.get("/delegation?return_to=me:delegations:-&next=x", headers=session()).status_code == 400
    )
    assert c.get("/delegation").status_code == 401


@pytest.mark.req("SE-03", "SE-56")
def test_the_callback_needs_the_same_person_and_state(setup: Any) -> None:
    c, gate, _, _ = setup
    _, q, flow = start(c, "me:delegations:-")
    assert back(c, q, flow, person="bert").status_code == 403
    other = c.get("/delegation/callback?state=other&code=c", headers=session(flow=flow))
    assert other.status_code == 400
    assert c.get("/delegation/callback?state=s&code=c", headers=session()).status_code == 400
    assert gate.granted == []


@pytest.mark.req("SE-03")
def test_a_failed_grant_keeps_the_inputs_of_the_card(setup: Any) -> None:
    c, gate, _, _ = setup
    gate.fail = True
    _, q, flow = start(c, "me:reminders:-", ("event", "room-check"))
    r = back(c, q, flow)
    assert r.status_code == 503
    assert 'value="event" checked' in r.text and 'value="room-check" checked' in r.text
    assert 'value="tools">' in r.text
    assert 'name="return_to" value="me:reminders:-"' in r.text


@pytest.mark.req("SE-03", "OP-09")
def test_grant_and_revocation_each_write_one_audit_row_with_the_correlation_id(
    setup: Any,
) -> None:
    c, gate, _, rows = setup
    _, q, flow = start(c, "me:delegations:-")
    back(c, q, flow)
    r = c.get("/api/v1/me/delegations", headers={"Authorization": "Bearer t-anna"})
    assert r.status_code == 200 and r.json()[0]["id"] == did(1)
    r = c.delete(
        f"/api/v1/me/delegations/{did(1)}/assist.tools",
        headers={
            "Authorization": "Bearer t-anna",
            "Idempotency-Key": "k1",
            "X-Correlation-Id": "cid-revoke-1",
        },
    )
    assert r.status_code == 204 and gate.revoked == [("anna", did(1), "assist.tools")]
    granted, revoked = rows
    assert granted["event"] == "delegation_granted" and granted["sub"] == "anna"
    assert revoked["event"] == "delegation_revoked" and revoked["correlation_id"] == "cid-revoke-1"
    assert granted["object_ref"] == {"type": "delegation", "id": did(1)}
    for row in rows:
        validate_event(row)
        assert "code-1" not in json.dumps(row)


@pytest.mark.req("SE-03", "SE-56")
def test_revocation_is_per_purpose_of_the_persons_own_delegation(setup: Any) -> None:
    c, gate, _, rows = setup
    _, q, flow = start(c, "me:delegations:-")
    back(c, q, flow)

    def revoke(path: str, token: str = "t-anna") -> int:
        h = {"Authorization": f"Bearer {token}", "Idempotency-Key": path + token}
        return int(c.delete(f"/api/v1/me/delegations/{path}", headers=h).status_code)

    assert revoke(f"{did(1)}/flow.run") == 422
    assert revoke(f"{did(1)}/unknown") == 422
    assert revoke("d1/assist.event") == 422
    assert revoke(f"{did(1)}/assist.event", "t-bert") == 404
    assert revoke(f"{did(9)}/assist.event") == 404
    assert gate.revoked == [] and len(rows) == 1


@pytest.mark.req("SE-03")
def test_a_receipt_with_another_value_is_not_shown(setup: Any) -> None:
    c, *_ = setup
    for value in ("2027-13-01", "tomorrow", "2027-05-21<script>"):
        page = c.get("/chat", params={"delegation_until": value}, headers=session(**DE))
        assert "Vollmacht erteilt bis" not in page.text


def _held_rule(store: MemoryReminders, person: str) -> str:
    occasion = Occasion("mcp-paperless", Condition(17), "einmalig", NOW).as_dict()
    saved = asyncio.run(store.create_occasion(person, "Rechnung", occasion, "UTC", check_at=NOW))
    asyncio.run(post_restore(store, now=NOW))
    return saved.id


@pytest.mark.req("SE-03", "OP-05")
@pytest.mark.parametrize(
    ("purposes", "released"), [(("event", "tools"), True), (("tools",), False)]
)
def test_a_new_grant_for_occasions_releases_her_held_reminders(
    tmp_path: Path, purposes: tuple[str, ...], released: bool
) -> None:
    # ASS-19-A4: held after a restore "until the person grants again".
    path = tmp_path / "services.json"
    write_catalog(path)
    gate, rows = StandInGate(), list[dict[str, Any]]()
    audit = AuditLog(emit=rows.append)
    flow = DelegationFlow(
        gate,
        issuer="https://auth.example.org/realms/papaia",
        client_id="assist-gate",
        public_url="https://assistant.example.org",
        catalog=CatalogFile(path),
        audit=audit,
        now=lambda: NOW,
    )
    store = MemoryReminders()
    mine, bert = _held_rule(store, "anna"), _held_rule(store, "bert")
    state = Installation(delegation=flow, reminders=store, audit=audit, clock=lambda: NOW)
    c = Client(create_app(state, StaticVerifier(TOKENS)))
    _, q, cookie = start(c, "me:delegations:-", purposes)
    r = c.get(
        f"/delegation/callback?state={q['state']}&code=code-1",
        headers=session("anna", flow=cookie, **{"X-Correlation-Id": "cid-grant-1"}),
    )
    assert r.status_code == 303
    held = asyncio.run(store.get("anna", mine))
    assert held is not None
    assert held.state == ("geplant" if released else "angehalten")
    # Only her own rules: bert's stays held.
    assert asyncio.run(store.get("bert", bert)).state == "angehalten"  # type: ignore[union-attr]
    releases = [row for row in rows if row.get("operation") == "reminder_release"]
    if not released:
        assert releases == []
        return
    (row,) = releases
    assert row["sub"] == "anna" and row["effect"] == "write"
    assert row["correlation_id"] == "cid-grant-1"
    assert row["detail"] == {"objects": ["reminders"], "count": 1}
    validate_event(row)
    # The released rule is checked again one interval after the grant.
    assert held.due_at == NOW + timedelta(seconds=state.occasion_check_s)


# -- the delegations on the transparency page -------------------------------------


@pytest.mark.req("SE-03", "FA-76")
def test_the_transparency_page_shows_the_delegations_the_gate_holds(setup: Any) -> None:
    """The page says "none" only when the gate holds none, and never when it cannot tell."""
    c, gate, *_ = setup
    none = "Sie haben Ihrem Assistant keine Vollmacht erteilt."
    assert none in c.get("/transparency", headers=session(**DE)).text
    _, q, flow = start(c, "me:delegations:-")
    assert back(c, q, flow).status_code == 303
    page = c.get("/transparency", headers=session(**DE)).text
    assert none not in page
    assert 'data-delegation="assist.event"' in page and 'data-delegation="assist.tools"' in page
    assert "Funktionen und Abläufe im Gespräch mit Ihren Rechten" in page
    # Another person sees nothing of it.
    other = c.get("/transparency", headers=session("bert", **DE)).text
    assert none in other and "data-delegation" not in other

    async def away(_person: str) -> list[dict[str, Any]]:
        raise PermissionError("gate unreachable")

    gate.delegation_list = away
    page = c.get("/transparency", headers=session(**DE)).text
    assert "Ihre Vollmachten können gerade nicht gelesen werden." in page and none not in page


@pytest.mark.req("SE-03", "SE-56")
def test_a_purpose_is_withdrawn_on_the_transparency_page(setup: Any) -> None:
    c, gate, _, rows = setup
    _, q, flow = start(c, "me:delegations:-")
    back(c, q, flow)
    url = f"/transparency?withdraw={did(1)}.assist.tools"
    page = c.get(url, headers=session(**DE)).text
    assert 'action="/transparency/withdraw"' in page
    form = {"csrf": "c1", "delegation": did(1), "purpose": "assist.tools"}
    for person, change, status in (
        ("anna", {"csrf": "bad"}, 403),
        ("bert", {}, 404),
        ("anna", {"purpose": "assist.room-check"}, 404),
    ):
        data = {**form, **change}
        r = c.post("/transparency/withdraw", headers=session(person), data=data)
        assert r.status_code == status
    assert gate.revoked == []
    r = c.post("/transparency/withdraw", headers=session(), data=form)
    assert r.status_code == 303 and r.headers["location"] == "/transparency"
    assert gate.revoked == [("anna", did(1), "assist.tools")]
    assert rows[-1]["event"] == "delegation_revoked" and rows[-1]["sub"] == "anna"
