"""The assistant on a stack without the platform's connection registry (ASS-40-A6).

Mail and calendar reach the person only through the registry
(`ASSIST_CONNECT_URL`, ADR 0020). Without it no page offers them: the
overview and the page "Abilities" leave mail and calendar out, the navigation
has no row "Linked accounts", and the page itself answers like one that does
not exist. With the registry wired the same pages offer them again.

A waiting approval of the identity provider (CIBA, SE-03) is the one thing the
page still holds without the registry: while the signed-in person has one, the
navigation leads there again, and the grant routes of the registry stay closed.
"""

from __future__ import annotations

import pytest
from standins.connect import StandInPersonRegistry

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.state import Installation

from .asgi import Client
from .platform import platform
from .test_connections_page import StandInGate

TOKENS = {"t-anna": Caller("anna", frozenset({"assist-member"}))}
PAGES = ("/", "/chat", "/rooms", "/abilities", "/settings", "/transparency", "/help")
MAIL_TEXTS = {
    "en": ("Mail and calendar", "Connect or change accounts"),
    "de": ("Postfach und Kalender", "Konten verbinden oder ändern"),
}
EMPTY = {
    "en": "No further ability is set up in this installation.",
    "de": "In dieser Installation ist keine weitere Fähigkeit eingerichtet.",
}


def _client(*, wired: bool) -> Client:
    reg = StandInPersonRegistry() if wired else None
    s = Installation(connections=reg, platform=platform())
    return Client(create_app(s, StaticVerifier(TOKENS)))


def _anna(lang: str) -> dict[str, str]:
    return {"Authorization": "Bearer t-anna", "Cookie": "assist_csrf=c1", "Accept-Language": lang}


@pytest.mark.req("AR-18")
@pytest.mark.parametrize("lang", ["en", "de"])
def test_no_page_offers_mail_calendar_or_linked_accounts_without_the_registry(lang: str) -> None:
    c = _client(wired=False)
    for path in PAGES:
        r = c.get(path, headers=_anna(lang))
        assert r.status_code == 200, path
        assert 'href="/connections"' not in r.text, path
        for text in MAIL_TEXTS[lang]:
            assert text not in r.text, (path, text)
    abilities = c.get("/abilities", headers=_anna(lang)).text
    assert 'id="as-mail"' not in abilities
    # With nothing beyond the conversation the page says what still works there.
    assert EMPTY[lang] in abilities and 'href="/chat"' in abilities


@pytest.mark.req("SE-56", "AR-18")
def test_the_connections_page_is_not_there_without_the_registry() -> None:
    c = _client(wired=False)
    assert c.get("/connections", headers=_anna("en")).status_code == 404
    # Writing calls find nothing to write to either.
    r = c.post("/connections", headers=_anna("en"), data={"csrf": "c1", "label": "x"})
    assert r.status_code == 404
    assert c.get("/connections", headers=_anna("en")).status_code == 404


@pytest.mark.req("AR-18")
def test_with_the_registry_the_pages_offer_mail_calendar_and_linked_accounts() -> None:
    c = _client(wired=True)
    home = c.get("/", headers=_anna("en")).text
    assert "Mail and calendar" in home and 'href="/connections"' in home
    abilities = c.get("/abilities", headers=_anna("en")).text
    assert 'id="as-mail"' in abilities and "Connect or change accounts" in abilities
    assert c.get("/connections", headers=_anna("en")).status_code == 200


def _approval_client() -> tuple[Client, object, object, StandInGate]:
    """No registry, but assist-gate and the identity provider's approvals are wired."""
    from standins.keycloak import ISSUER, StandInKeycloak  # noqa: PLC0415

    from app.api.approvals import Approvals  # noqa: PLC0415
    from app.api.registry_grant_flow import GrantFlow  # noqa: PLC0415

    kc = StandInKeycloak()
    approvals = Approvals(kc.client(), issuer=ISSUER, gate_client="assist-gate")
    gate = StandInGate()
    flow = GrantFlow(gate, issuer=ISSUER, client_id="assist-gate", public_url="http://assist.test")
    s = Installation(approvals=approvals, registry_grant=flow, platform=platform())
    return Client(create_app(s, StaticVerifier(TOKENS))), kc, approvals, gate


def _ask(c: Client, kc: object, person: str, code: str) -> None:
    from standins.keycloak import ISSUER  # noqa: PLC0415

    channel = kc._jwt(sub=person, aud=ISSUER, azp="assist-gate")  # type: ignore[attr-defined]
    kc.notified.append({"token": channel, "message": code})  # type: ignore[attr-defined]
    r = c.post(
        "/ciba/notify",
        headers={"Authorization": f"Bearer {channel}"},
        json={"login_hint": person, "binding_message": code},
    )
    assert r.status_code == 201


@pytest.mark.req("SE-03", "AR-18")
@pytest.mark.parametrize("lang", ["en", "de"])
def test_a_waiting_approval_is_reachable_from_the_conversation(lang: str) -> None:
    c, kc, approvals, _ = _approval_client()
    # Nothing waits: the navigation has no row to the page.
    assert 'href="/connections"' not in c.get("/chat", headers=_anna(lang)).text
    # A request of another person does not open the row for anna.
    _ask(c, kc, "ben", "Assist-8")
    assert 'href="/connections"' not in c.get("/chat", headers=_anna(lang)).text
    _ask(c, kc, "anna", "Assist-9")
    chat = c.get("/chat", headers=_anna(lang))
    assert chat.status_code == 200 and 'href="/connections"' in chat.text
    page = c.get("/connections", headers=_anna(lang))
    assert page.status_code == 200 and "Assist-9" in page.text
    # Mail and calendar stay hidden: only the request is offered.
    for text in MAIL_TEXTS[lang]:
        assert text not in chat.text
    [pending] = approvals.pending_of("anna")  # type: ignore[attr-defined]
    r = c.post(
        f"/connections/approval/{pending.id}",
        headers=_anna(lang),
        data={"csrf": "c1", "allow": "1"},
    )
    assert r.status_code == 303 and r.headers["location"] == "/chat"
    # Answered: the row is gone again.
    assert 'href="/connections"' not in c.get("/chat", headers=_anna(lang)).text


@pytest.mark.req("SE-03")
def test_after_one_answer_further_requests_of_the_person_stay_on_the_page() -> None:
    c, kc, approvals, _ = _approval_client()
    _ask(c, kc, "anna", "Assist-10")
    _ask(c, kc, "anna", "Assist-11")
    first, second = approvals.pending_of("anna")  # type: ignore[attr-defined]
    r = c.post(
        f"/connections/approval/{first.id}", headers=_anna("en"), data={"csrf": "c1", "allow": "0"}
    )
    assert r.status_code == 303 and r.headers["location"] == "/connections"
    page = c.get("/connections", headers=_anna("en"))
    assert page.status_code == 200 and second.message in page.text
    r = c.post(
        f"/connections/approval/{second.id}", headers=_anna("en"), data={"csrf": "c1", "allow": "0"}
    )
    assert r.status_code == 303 and r.headers["location"] == "/chat"


@pytest.mark.req("SE-56", "AR-18")
def test_the_grant_routes_are_not_there_without_the_registry() -> None:
    c, kc, _, gate = _approval_client()
    gate.grants["anna"] = ("code", "verifier", "http://assist.test/connections/grant/callback")
    for path in ("/connections/grant", "/connections/grant/revoke"):
        r = c.post(path, headers=_anna("en"), data={"csrf": "c1"})
        assert r.status_code == 404, path
    r = c.get("/connections/grant/callback?state=s&code=c", headers=_anna("en"))
    assert r.status_code == 404
    # Nothing was changed at the gate, even with a request waiting.
    _ask(c, kc, "anna", "Assist-12")
    r = c.post("/connections/grant/revoke", headers=_anna("en"), data={"csrf": "c1"})
    assert r.status_code == 404
    assert "anna" in gate.grants
