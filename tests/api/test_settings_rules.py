"""The same rules on the REST surface as in the contract (FA-77, FA-78, DS-07, SE-21, SE-56).

REST and the command line write the same values as the settings page and the
contract of the personal settings area. They refuse what the organisation has
not released, need a recent sign-in to allow more, and do not overwrite a
change made in the meantime when they name the version they read. Checked
with a stand-in token verifier, not against a live identity service.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from app.api.app import create_app
from app.api.auth import Caller
from app.api.state import Installation

from .asgi import Client
from .signed_in import Aged, AgedVerifier

USER = frozenset({"assist-member"})
TOKENS: dict[str, Caller | Aged] = {
    "t-anna": Caller("anna", USER),
    "t-anna-fresh": Aged(Caller("anna", USER)),
    "t-ben": Caller("ben", USER),
}
SETTINGS = "/api/v1/me/settings"


def client(state: Installation | None = None) -> tuple[Client, Installation]:
    s = state or Installation()
    return Client(create_app(s, AgedVerifier(TOKENS))), s


def h(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": f"k{time.time_ns()}", **extra}


@pytest.mark.req("FA-77", "DS-07")
def test_rest_refuses_group_modes_the_organisation_has_not_released() -> None:
    c, s = client()
    for body in ({"attentive_mode": True}, {"group_mode": "attentive"}):
        r = c.patch(SETTINGS, headers=h("t-anna-fresh"), json=body)
        assert r.status_code == 422
        assert r.json()["code"] == "ASSIST-SETTINGS-NOT-OFFERED"
    assert "anna" not in s.settings or s.settings["anna"]["attentive_mode"] is False
    c, s = client(Installation(group_mode="attentive"))
    r = c.patch(SETTINGS, headers=h("t-anna"), json={"attentive_mode": True})
    assert r.status_code == 200
    assert s.settings["anna"]["attentive_mode"] is True


@pytest.mark.req("FA-77", "SE-21", "SE-56")
def test_rest_needs_a_recent_sign_in_to_allow_more_and_none_to_allow_less() -> None:
    c, s = client()
    assert (
        c.patch(SETTINGS, headers=h("t-anna"), json={"levels": {"mail.mark": 0}}).status_code == 200
    )
    widening: tuple[dict[str, Any], ...] = (
        {"levels": {"mail.mark": 2}},
        {"approval_path": "chat"},
        {"learning_mode": "silent"},
        {"disclose_to_assistants": "details"},
    )
    for body in widening:
        r = c.patch(SETTINGS, headers=h("t-anna"), json=body)
        assert r.status_code == 403, body
        assert r.json()["code"] == "step_up_required"
        assert r.json()["max_age"] == 300
    assert s.settings["anna"]["levels"]["mail.mark"] == 0
    assert s.settings["anna"]["learning_mode"] == "ask"
    for body in widening:
        assert c.patch(SETTINGS, headers=h("t-anna-fresh"), json=body).status_code == 200
    assert s.settings["anna"]["levels"]["mail.mark"] == 2
    # Not touching the guarantee set: no sign-in needed.
    assert c.patch(SETTINGS, headers=h("t-anna"), json={"tone": "brief"}).status_code == 200


@pytest.mark.req("FA-77")
def test_rest_honours_the_version_it_is_sent() -> None:
    c, s = client()
    first = c.get(SETTINGS, headers=h("t-anna"))
    etag = first.headers["ETag"]
    assert etag.startswith('"')
    r = c.patch(SETTINGS, headers=h("t-anna", **{"If-Match": etag}), json={"tone": "brief"})
    assert r.status_code == 200
    assert r.headers["ETag"] != etag
    assert c.get(SETTINGS, headers=h("t-anna")).headers["ETag"] == r.headers["ETag"]
    stale = c.patch(SETTINGS, headers=h("t-anna", **{"If-Match": etag}), json={"tone": "friendly"})
    assert stale.status_code == 412
    assert stale.json()["code"] == "ASSIST-SETTINGS-STALE"
    assert stale.headers["ETag"] == r.headers["ETag"]
    assert s.settings["anna"]["tone"] == "brief"
    # Without a version the change applies, as before.
    assert c.patch(SETTINGS, headers=h("t-anna"), json={"tone": "neutral"}).status_code == 200


@pytest.mark.req("FA-78", "DS-07", "SE-21")
def test_a_start_profile_follows_the_same_rules() -> None:
    c, s = client()
    r = c.post(f"{SETTINGS}/profile", headers=h("t-anna"), json={"profile": "proactive"})
    assert r.status_code == 403
    assert r.json()["code"] == "step_up_required"
    assert s.settings["anna"]["learning_mode"] == "ask"
    r = c.post(f"{SETTINGS}/profile", headers=h("t-anna-fresh"), json={"profile": "proactive"})
    assert r.status_code == 200
    # Without the organisation's release the profile leaves the attentive mode off.
    assert r.json()["attentive_mode"] is False
    assert r.json()["learning_mode"] == "silent"
    # Back to the reserved profile allows less: no sign-in needed.
    r = c.post(f"{SETTINGS}/profile", headers=h("t-anna"), json={"profile": "reserved"})
    assert r.status_code == 200
    etag = c.get(SETTINGS, headers=h("t-anna")).headers["ETag"]
    c.patch(SETTINGS, headers=h("t-anna"), json={"tone": "brief"})
    r = c.post(
        f"{SETTINGS}/profile",
        headers=h("t-anna", **{"If-Match": etag}),
        json={"profile": "reserved"},
    )
    assert r.status_code == 412
    c, s = client(Installation(group_mode="attentive"))
    r = c.post(f"{SETTINGS}/profile", headers=h("t-anna-fresh"), json={"profile": "proactive"})
    assert r.json()["attentive_mode"] is True
