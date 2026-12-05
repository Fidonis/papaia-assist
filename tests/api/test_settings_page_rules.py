"""The same rules on the settings page (FA-77, FA-78, DS-07, SE-21, SE-56, AR-18).

The page offers only what the organisation released, carries the version it
shows so two open pages cannot overwrite each other silently, and asks for a
new sign-in before it allows more, keeping what the person entered. Checked
with a stand-in token verifier, not against a live identity service.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from standins.keycloak import client_auth

from app.api.app import create_app
from app.api.auth import Caller
from app.api.signin import WebSignIn
from app.api.state import Installation

from .asgi import Client
from .signed_in import Aged, AgedVerifier

USER = frozenset({"assist-member"})
TOKENS: dict[str, Caller | Aged] = {
    "t-anna": Caller("anna", USER),
    "t-anna-fresh": Aged(Caller("anna", USER)),
    "t-ben": Caller("ben", USER),
}


def client(state: Installation | None = None) -> tuple[Client, Installation]:
    s = state or Installation()
    return Client(create_app(s, AgedVerifier(TOKENS))), s


def page(token: str = "t-anna", **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Cookie": "assist_csrf=c1", **extra}


def version(html: str) -> str:
    found = re.findall(r'name="version" value="([^"]*)"', html)
    assert found, "the form carries no version"
    assert len(set(found)) == 1
    return str(found[0]).replace("&#34;", '"')


@pytest.mark.req("FA-77", "DS-07", "AR-18")
def test_the_page_offers_and_takes_only_released_group_modes() -> None:
    c, s = client()
    html = c.get("/settings", headers=page()).text
    assert 'name="group_mode" value="addressed_only"' in html
    assert 'name="group_mode" value="attentive"' not in html
    r = c.post(
        "/settings",
        headers=page(**{"Accept-Language": "de"}),
        data={"csrf": "c1", "group_mode": "attentive"},
    )
    assert r.status_code == 422
    assert "nicht freigegeben" in r.text
    assert "anna" not in s.settings or s.settings["anna"]["group_mode"] == "addressed_only"
    c, _ = client(Installation(group_mode="attentive"))
    html = c.get("/settings", headers=page()).text
    assert 'name="group_mode" value="attentive"' in html


@pytest.mark.req("FA-77", "AR-18")
def test_two_open_pages_do_not_overwrite_each_other_silently() -> None:
    c, s = client()
    first = c.get("/settings", headers=page()).text
    old = version(first)
    r = c.post("/settings", headers=page(), data={"csrf": "c1", "version": old, "tone": "brief"})
    assert r.status_code == 303
    r = c.post(
        "/settings",
        headers=page(**{"Accept-Language": "de"}),
        data={"csrf": "c1", "version": old, "learning_mode": "off"},
    )
    assert r.status_code == 409
    assert "in einem anderen Fenster geändert" in r.text
    # The page now shows the current values and their version.
    assert version(r.text) != old
    assert s.settings["anna"]["learning_mode"] == "ask"
    r = c.post(
        "/settings/profile",
        headers=page(),
        data={"csrf": "c1", "version": old, "profile": "reserved"},
    )
    assert r.status_code == 409
    assert s.settings["anna"]["tone"] == "brief"


@pytest.mark.req("FA-77", "SE-21", "SE-56", "AR-18")
def test_the_page_asks_for_a_new_sign_in_and_keeps_what_was_entered() -> None:
    c, s = client()
    current = version(c.get("/settings", headers=page()).text)
    r = c.post(
        "/settings",
        headers=page(**{"Accept-Language": "de"}),
        data={"csrf": "c1", "version": current, "learning_mode": "silent", "tone": "brief"},
    )
    assert r.status_code == 403
    assert "Bitte melden Sie sich erneut an" in r.text
    # One button, a plain form: it works without script and by keyboard.
    form = re.search(r'<form method="get" action="/signin"[^>]*>(.*?)</form>', r.text, re.S)
    assert form is not None
    assert 'name="next" value="/settings"' in form.group(1)
    assert 'name="fresh" value="1"' in form.group(1)
    assert "<button" in form.group(1)
    assert re.search(r'name="learning_mode" value="silent"\s+checked', r.text)
    assert s.settings["anna"]["learning_mode"] == "ask"
    # Someone else sees nothing of it.
    assert 'value="silent" checked' not in c.get("/settings", headers=page("t-ben")).text
    # Back from the new sign-in, the entries are still there to be saved.
    back = c.get("/settings", headers=page("t-anna-fresh", **{"Accept-Language": "de"}))
    assert re.search(r'name="learning_mode" value="silent"\s+checked', back.text)
    assert "Ihre Eingaben sind erhalten" in back.text
    assert s.settings["anna"]["learning_mode"] == "ask"
    r = c.post(
        "/settings",
        headers=page("t-anna-fresh"),
        data={"csrf": "c1", "version": version(back.text), "learning_mode": "silent"},
    )
    assert r.status_code == 303
    assert s.settings["anna"]["learning_mode"] == "silent"
    assert (
        "Ihre Eingaben sind erhalten"
        not in c.get("/settings", headers=page("t-anna-fresh", **{"Accept-Language": "de"})).text
    )


@pytest.mark.req("FA-78", "SE-21", "AR-18")
def test_a_start_profile_on_the_page_asks_for_a_new_sign_in_as_well() -> None:
    c, s = client()
    current = version(c.get("/settings", headers=page()).text)
    r = c.post(
        "/settings/profile",
        headers=page(),
        data={"csrf": "c1", "version": current, "profile": "proactive"},
    )
    assert r.status_code == 403
    assert re.search(r'name="learning_mode" value="silent"\s+checked', r.text)
    assert s.settings["anna"]["learning_mode"] == "ask"
    r = c.post(
        "/settings/profile",
        headers=page("t-anna-fresh"),
        data={"csrf": "c1", "version": current, "profile": "proactive"},
    )
    assert r.status_code == 303
    assert s.settings["anna"]["learning_mode"] == "silent"


@pytest.mark.req("SE-56", "AR-18")
def test_a_new_sign_in_is_asked_of_the_identity_provider_without_a_remembered_session() -> None:
    signin = WebSignIn(
        issuer="http://kc/realms/papaia",
        client_id="assist-web",
        client_auth=client_auth(),
        public_url="http://localhost:56500",
        http=httpx.AsyncClient(),
    )
    c = Client(create_app(Installation(), AgedVerifier(TOKENS), signin=signin))
    r = c.get("/signin?next=/settings&fresh=1")
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert q["prompt"] == "login" and q["max_age"] == "0"
    r = c.get("/signin?next=/settings")
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    assert "prompt" not in q and "max_age" not in q
