"""Server-rendered settings page (FA-77, FA-78, AR-18, SE-56, FA-70).

Sign-in for pages uses a session cookie; the code flow that issues it is
checked against a stand-in verifier here, not against a live identity service.
"""

from __future__ import annotations

import re

import pytest

from app.api.app import create_app
from app.api.auth import Caller, StaticVerifier
from app.api.operations import BY_NAME
from app.api.state import Installation

from .asgi import Client

TOKENS = {"t-anna": Caller("anna", frozenset({"assist-member"}))}


def page_client() -> tuple[Client, Installation]:
    s = Installation()
    return Client(create_app(s, StaticVerifier(TOKENS))), s


def signed_in(**extra: str) -> dict[str, str]:
    return {"Authorization": "Bearer t-anna", "Cookie": "assist_csrf=c1", **extra}


@pytest.mark.req("SE-56")
def test_page_needs_sign_in() -> None:
    c, _ = page_client()
    assert c.get("/settings").status_code == 401


@pytest.mark.req("FA-77", "AR-18")
def test_settings_page_offers_only_allowed_levels() -> None:
    c, _ = page_client()
    r = c.get("/settings", headers=signed_in(**{"Accept-Language": "de"}))
    assert r.status_code == 200
    html = r.text
    assert "Einstellungen" in html
    offered = re.findall(r'name="level:mail.send_external" value="(\d)"', html)
    assert offered == ["0", "1"]
    assert 'name="level:payment.execute"' not in html
    assert "zahlt nichts" in html


@pytest.mark.req("FA-77")
def test_form_change_is_applied_and_journalled() -> None:
    c, s = page_client()
    r = c.post(
        "/settings",
        headers=signed_in(),
        data={"csrf": "c1", "learning_mode": "off", "level:mail.draft": "1"},
    )
    assert r.status_code == 303
    assert s.settings["anna"]["learning_mode"] == "off"
    assert s.settings["anna"]["levels"]["mail.draft"] == 1
    assert s.chain.entries[-1].kind == "settings.changed"


@pytest.mark.req("FA-77", "SE-56")
def test_form_without_csrf_token_is_refused() -> None:
    c, s = page_client()
    r = c.post("/settings", headers=signed_in(), data={"learning_mode": "off"})
    assert r.status_code == 403
    assert "anna" not in s.settings or s.settings["anna"]["learning_mode"] == "ask"


@pytest.mark.req("FA-77")
def test_form_above_ceiling_shows_the_catalogue_text() -> None:
    c, _ = page_client()
    r = c.post(
        "/settings",
        headers=signed_in(**{"Accept-Language": "de"}),
        data={"csrf": "c1", "level:mail.send_external": "3"},
    )
    assert r.status_code == 422
    assert "über der Obergrenze" in r.text


@pytest.mark.req("FA-70")
def test_every_page_action_names_an_operation() -> None:
    c, _ = page_client()
    html = c.get("/settings", headers=signed_in()).text
    ops = set(re.findall(r'data-operation="([a-z_]+)"', html))
    assert ops == {"settings_change", "settings_profile"}
    assert ops <= set(BY_NAME)


def _brand(html: str) -> str:
    return html.split('data-pk-zone="brand"', 1)[1].split("</div>", 1)[0]


@pytest.mark.req("AR-18")
def test_without_a_catalog_the_frame_shows_the_papaia_brand() -> None:
    c, _ = page_client()
    html = c.get("/settings", headers=signed_in()).text
    brand = _brand(html)
    assert '<span class="pk-brand-name">papaia</span>' in brand
    assert '<span class="pk-brand-suffix">by Fidonis</span>' in brand
    assert "<title>Settings – Assistant – papaia</title>" in html


@pytest.mark.req("AR-18")
def test_an_installation_can_rename_the_brand_and_drop_the_suffix() -> None:
    from app.shell import Branding, branding_from_env  # noqa: PLC0415

    b = branding_from_env({"ASSIST_BRAND_NAME": "Muster", "ASSIST_BRAND_TAGLINE": ""})
    assert b == Branding(name="Muster", suffix="")
    assert branding_from_env({}) == Branding()
    # Control characters are dropped and the length is capped as the shell takes it.
    assert branding_from_env({"ASSIST_BRAND_NAME": "A\x00B" + "x" * 80}).name == "AB" + "x" * 58
    s = Installation(branding=b)
    html = Client(create_app(s, StaticVerifier(TOKENS))).get("/settings", headers=signed_in()).text
    brand = _brand(html)
    assert "Muster" in brand and "by Fidonis" not in brand
